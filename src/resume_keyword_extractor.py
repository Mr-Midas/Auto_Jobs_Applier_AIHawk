import re
from pathlib import Path
from typing import List, Optional

import yaml
from loguru import logger

try:
    from pdfminer.high_level import extract_text as pdf_extract_text
    PDFMINER_AVAILABLE = True
except ImportError:
    PDFMINER_AVAILABLE = False


# Common skills to look for in free-text PDF parsing
_TECH_SKILLS = {
    "python", "java", "javascript", "typescript", "c++", "c#", "sql", "html", "css",
    "react", "angular", "vue", "node.js", "django", "flask", "fastapi",
    "aws", "azure", "gcp", "docker", "kubernetes", "linux", "git",
    "excel", "word", "powerpoint", "microsoft office", "google workspace",
    "tableau", "power bi", "salesforce", "jira", "confluence",
    "photoshop", "illustrator", "figma", "canva",
    "machine learning", "data analysis", "data science", "ai",
    "customer service", "communication", "leadership", "teamwork",
    "project management", "time management", "problem solving",
    "writing", "research", "presentation", "negotiation",
}

_SECTION_HEADERS = {
    "experience", "work experience", "work history", "employment",
    "education", "skills", "certifications", "projects", "summary",
    "objective", "professional summary", "technical skills",
}


def extract_from_yaml(yaml_content: str) -> List[str]:
    """Extract search keywords from a plain_text_resume.yaml string.

    Pulls skills, job titles, field of study, interests, and certification
    names from the structured YAML data.  No LLM calls — pure local parsing.
    """
    try:
        data = yaml.safe_load(yaml_content)
    except yaml.YAMLError as e:
        logger.warning(f"Failed to parse resume YAML: {e}")
        return []

    keywords = set()

    # Skills from experience
    for exp in data.get("experience_details") or []:
        position = exp.get("position")
        if position:
            keywords.add(position.strip())
        for skill in exp.get("skills_acquired") or []:
            if skill and isinstance(skill, str):
                keywords.add(skill.strip())

    # Field of study — take the core part before "with" or "emphasis"
    for edu in data.get("education_details") or []:
        field = edu.get("field_of_study")
        if field:
            # "Exercise Science and Health Promotion with Pre-Physical Therapy Concentration"
            # → "Exercise Science"
            core = re.split(r'\s+with\s+', field, flags=re.IGNORECASE)[0]
            core = re.split(r'\s+emphasis\s+', core, flags=re.IGNORECASE)[0]
            core = re.split(r'\s+focus\s+', core, flags=re.IGNORECASE)[0]
            core = core.strip()
            if core and len(core) < 60:
                keywords.add(core)

    # Interests
    for interest in data.get("interests") or []:
        if isinstance(interest, str) and interest.strip():
            keywords.add(interest.strip())

    # Certification names — take the core part
    for cert in data.get("certifications") or []:
        name = cert.get("name") if isinstance(cert, dict) else str(cert)
        if name:
            # "Microsoft Word Certified" → "Microsoft Word"
            cleaned = re.sub(r'\s+Certified$', '', name).strip()
            if cleaned:
                keywords.add(cleaned)

    keywords.discard("")
    result = sorted(keywords)
    logger.debug(f"Extracted {len(result)} keywords from YAML resume: {result}")
    return result


def extract_from_pdf(pdf_path: str) -> List[str]:
    """Extract search keywords from a PDF resume using pdfminer.

    Uses heuristic section detection and noun-phrase extraction.
    No LLM calls — fully local.
    """
    if not PDFMINER_AVAILABLE:
        logger.warning("pdfminer.six not installed — cannot extract from PDF. "
                       "Install with: pip install pdfminer.six")
        return []

    path = Path(pdf_path)
    if not path.exists():
        logger.warning(f"PDF resume not found: {pdf_path}")
        return []

    try:
        text = pdf_extract_text(str(path))
    except Exception as e:
        logger.warning(f"Failed to extract text from PDF: {e}")
        return []

    if not text or not text.strip():
        logger.warning("PDF produced no extractable text.")
        return []

    keywords = set()
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    # Find section boundaries
    section_starts = {}
    for i, line in enumerate(lines):
        lower = line.lower().rstrip(":")
        if lower in _SECTION_HEADERS or any(h in lower for h in _SECTION_HEADERS):
            section_starts[lower] = i

    # Extract from "skills" or "technical skills" section if found
    skills_idx = None
    for header in ("skills", "technical skills"):
        if header in section_starts:
            skills_idx = section_starts[header]
            break

    if skills_idx is not None:
        # Grab lines until next section header
        for line in lines[skills_idx + 1:]:
            lower = line.lower().rstrip(":")
            if lower in _SECTION_HEADERS or any(h in lower for h in _SECTION_HEADERS):
                break
            # Split on commas, pipes, bullets
            for chunk in re.split(r'[,|•·–—]', line):
                chunk = chunk.strip().lstrip("-*▪▸►")
                if chunk and len(chunk) < 60:
                    keywords.add(chunk)

    # Extract job titles from experience section
    exp_idx = None
    for header in ("experience", "work experience", "work history", "employment"):
        if header in section_starts:
            exp_idx = section_starts[header]
            break

    if exp_idx is not None:
        for line in lines[exp_idx + 1:]:
            lower = line.lower().rstrip(":")
            if lower in _SECTION_HEADERS or any(h in lower for h in _SECTION_HEADERS):
                break
            # Heuristic: lines that look like titles are short and not bullet points
            if not line.startswith(("-", "*", "•", "▪")) and len(line) < 80:
                # Could be "Company Name — Title" or just "Title"
                for sep in (" — ", " - ", " | ", ", "):
                    if sep in line:
                        parts = line.split(sep)
                        for part in parts:
                            part = part.strip()
                            if part and len(part) < 60:
                                keywords.add(part)
                        break
                else:
                    if len(line) < 60:
                        keywords.add(line)

    # Scan full text for known tech skills
    text_lower = text.lower()
    for skill in _TECH_SKILLS:
        if skill in text_lower:
            keywords.add(skill.title() if len(skill) > 3 else skill.upper())

    # Extract noun-like phrases from the full text
    keywords.update(_extract_noun_phrases(text))

    # Cleanup
    keywords = {k for k in keywords if len(k) > 1 and len(k) < 80}
    keywords.discard("")
    result = sorted(keywords)
    logger.debug(f"Extracted {len(result)} keywords from PDF resume: {result}")
    return result


def _extract_noun_phrases(text: str) -> set:
    """Extract likely noun phrases (2-4 word chunks) from text.

    Simple heuristic: capitalized words that appear together, or words
    matching known skill patterns.
    """
    phrases = set()
    # Match capitalized word sequences (e.g., "Customer Service", "Data Entry")
    for match in re.finditer(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b', text):
        phrase = match.group(1).strip()
        if 2 <= len(phrase.split()) <= 5 and len(phrase) < 60:
            phrases.add(phrase)
    return phrases
