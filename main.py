import os
import re
import sys
import json
from datetime import datetime, timedelta
from pathlib import Path
import yaml
import click
from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.common.exceptions import WebDriverException
from lib_resume_builder_AIHawk import Resume, FacadeManager, ResumeGenerator, StyleManager
from src.utils import chrome_browser_options
from src.llm.llm_manager import GPTAnswerer
from src.aihawk_authenticator import AIHawkAuthenticator
from src.aihawk_bot_facade import AIHawkBotFacade
from src.aihawk_job_manager import AIHawkJobManager
from src.job_application_profile import JobApplicationProfile
from loguru import logger

# Suppress stderr only during specific operations
original_stderr = sys.stderr

_RESUME_PROMPT_STATE_FILE = Path("data_folder/resume_prompt_state.json")
_RESUME_PROMPT_INTERVAL_DAYS = 30


def _load_resume_prompt_state() -> dict:
    if _RESUME_PROMPT_STATE_FILE.exists():
        try:
            with open(_RESUME_PROMPT_STATE_FILE, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {"last_prompted": None, "resume_path": ""}


def _save_resume_prompt_state(state: dict):
    with open(_RESUME_PROMPT_STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def _should_prompt_resume_update() -> bool:
    state = _load_resume_prompt_state()
    last = state.get("last_prompted")
    if not last:
        return True
    try:
        last_date = datetime.fromisoformat(last)
        return datetime.now() - last_date > timedelta(days=_RESUME_PROMPT_INTERVAL_DAYS)
    except ValueError:
        return True


def _prompt_resume_path(config_path: Path) -> str:
    """Ask the user if they want to update their resume PDF path.

    Returns the resume path string (may be empty if declined).
    Also writes the choice back to config.yaml.
    """
    # Read current config to show existing path
    current_resume_path = ""
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        current_resume_path = cfg.get("resume_path", "")
    except Exception:
        pass

    display = current_resume_path if current_resume_path else "(none set)"
    print(f"\n--- Resume Path Update ---")
    print(f"Current resume path: {display}")
    print("The bot can derive job search keywords from your resume PDF.")
    print("Your resume data stays LOCAL — no cloud AI calls.\n")

    choice = input("Update resume path? [y/N]: ").strip().lower()
    if choice != "y":
        # Record that we prompted, keep existing path
        state = _load_resume_prompt_state()
        state["last_prompted"] = datetime.now().isoformat()
        _save_resume_prompt_state(state)
        return current_resume_path

    new_path = input("Enter full path to resume PDF (or empty to clear): ").strip()
    # Remove surrounding quotes if present
    new_path = new_path.strip('"').strip("'")

    if new_path and not Path(new_path).exists():
        print(f"Warning: File not found at '{new_path}'. Keeping current path.")
        return current_resume_path

    # Write back to config.yaml
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        cfg["resume_path"] = new_path
        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(cfg, f, default_flow_style=False, sort_keys=False)
        print(f"Resume path updated to: {new_path or '(cleared)'}")
    except Exception as e:
        logger.warning(f"Failed to write resume path to config: {e}")

    # Record prompt time
    state = _load_resume_prompt_state()
    state["last_prompted"] = datetime.now().isoformat()
    state["resume_path"] = new_path
    _save_resume_prompt_state(state)

    return new_path

class ConfigError(Exception):
    pass

class ConfigValidator:
    @staticmethod
    def validate_email(email: str) -> bool:
        return re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email) is not None
    
    @staticmethod
    def validate_yaml_file(yaml_path: Path) -> dict:
        try:
            with open(yaml_path, 'r') as stream:
                return yaml.safe_load(stream)
        except yaml.YAMLError as exc:
            raise ConfigError(f"Error reading file {yaml_path}: {exc}")
        except FileNotFoundError:
            raise ConfigError(f"File not found: {yaml_path}")

    @staticmethod
    def validate_config(config_yaml_path: Path) -> dict:
        parameters = ConfigValidator.validate_yaml_file(config_yaml_path)
        required_keys = {
            'remote': bool,
            'experienceLevel': dict,
            'jobTypes': dict,
            'date': dict,
            'positions': list,
            'locations': list,
            'location_blacklist': list,
            'distance': int,
            'company_blacklist': list,
            'title_blacklist': list,
            'llm_model_type': str,
            'llm_model': str
        }

        for key, expected_type in required_keys.items():
            if key not in parameters:
                if key in ['company_blacklist', 'title_blacklist', 'location_blacklist']:
                    parameters[key] = []
                else:
                    raise ConfigError(f"Missing or invalid key '{key}' in config file {config_yaml_path}")
            elif not isinstance(parameters[key], expected_type):
                if key in ['company_blacklist', 'title_blacklist', 'location_blacklist'] and parameters[key] is None:
                    parameters[key] = []
                else:
                    raise ConfigError(f"Invalid type for key '{key}' in config file {config_yaml_path}. Expected {expected_type}.")

        # Validate experience levels, ensure they are boolean
        experience_levels = ['internship', 'entry', 'associate', 'mid-senior level', 'director', 'executive']
        for level in experience_levels:
            if not isinstance(parameters['experienceLevel'].get(level), bool):
                raise ConfigError(f"Experience level '{level}' must be a boolean in config file {config_yaml_path}")

        # Validate job types, ensure they are boolean
        job_types = ['full-time', 'contract', 'part-time', 'temporary', 'internship', 'other', 'volunteer']
        for job_type in job_types:
            if not isinstance(parameters['jobTypes'].get(job_type), bool):
                raise ConfigError(f"Job type '{job_type}' must be a boolean in config file {config_yaml_path}")

        # Validate date filters
        date_filters = ['all time', 'month', 'week', '24 hours']
        for date_filter in date_filters:
            if not isinstance(parameters['date'].get(date_filter), bool):
                raise ConfigError(f"Date filter '{date_filter}' must be a boolean in config file {config_yaml_path}")

        # Validate positions and locations as lists of strings
        if not all(isinstance(pos, str) for pos in parameters['positions']):
            raise ConfigError(f"'positions' must be a list of strings in config file {config_yaml_path}")
        if not all(isinstance(loc, str) for loc in parameters['locations']):
            raise ConfigError(f"'locations' must be a list of strings in config file {config_yaml_path}")

        # Validate distance
        approved_distances = {0, 5, 10, 25, 50, 100}
        if parameters['distance'] not in approved_distances:
            raise ConfigError(f"Invalid distance value in config file {config_yaml_path}. Must be one of: {approved_distances}")

        # Ensure blacklists are lists
        for blacklist in ['company_blacklist', 'title_blacklist','location_blacklist']:
            if not isinstance(parameters.get(blacklist), list):
                raise ConfigError(f"'{blacklist}' must be a list in config file {config_yaml_path}")
            if parameters[blacklist] is None:
                parameters[blacklist] = []

        return parameters

    @staticmethod
    def validate_secrets(secrets_yaml_path: Path) -> dict:
        secrets = ConfigValidator.validate_yaml_file(secrets_yaml_path)
        mandatory_secrets = ['llm_api_key', 'linkedin_email', 'linkedin_password']

        for secret in mandatory_secrets:
            if secret not in secrets:
                raise ConfigError(f"Missing secret '{secret}' in file {secrets_yaml_path}")

        if not secrets['llm_api_key']:
            raise ConfigError(f"llm_api_key cannot be empty in secrets file {secrets_yaml_path}.")
        if not secrets['linkedin_email']:
            raise ConfigError(f"linkedin_email cannot be empty in secrets file {secrets_yaml_path}.")
        if not secrets['linkedin_password']:
            raise ConfigError(f"linkedin_password cannot be empty in secrets file {secrets_yaml_path}.")
        return secrets

class FileManager:
    @staticmethod
    def validate_data_folder(app_data_folder: Path) -> tuple:
        if not app_data_folder.exists() or not app_data_folder.is_dir():
            raise FileNotFoundError(f"Data folder not found: {app_data_folder}")

        required_files = ['secrets.yaml', 'config.yaml', 'plain_text_resume.yaml']
        missing_files = [file for file in required_files if not (app_data_folder / file).exists()]
        
        if missing_files:
            raise FileNotFoundError(f"Missing files in the data folder: {', '.join(missing_files)}")

        output_folder = app_data_folder / 'output'
        output_folder.mkdir(exist_ok=True)
        return (app_data_folder / 'secrets.yaml', app_data_folder / 'config.yaml', app_data_folder / 'plain_text_resume.yaml', output_folder)

    @staticmethod
    def file_paths_to_dict(resume_file: Path | None, plain_text_resume_file: Path) -> dict:
        if not plain_text_resume_file.exists():
            raise FileNotFoundError(f"Plain text resume file not found: {plain_text_resume_file}")

        result = {'plainTextResume': plain_text_resume_file}

        if resume_file:
            if not resume_file.exists():
                raise FileNotFoundError(f"Resume file not found: {resume_file}")
            result['resume'] = resume_file

        return result

def init_browser() -> webdriver.Chrome:
    try:
        options = chrome_browser_options()
        service = ChromeService(ChromeDriverManager().install())
        return webdriver.Chrome(service=service, options=options)
    except Exception as e:
        raise RuntimeError(f"Failed to initialize browser: {str(e)}")

def create_and_run_bot(parameters, secrets):
    try:
        style_manager = StyleManager()
        resume_generator = ResumeGenerator()
        with open(parameters['uploads']['plainTextResume'], "r", encoding='utf-8') as file:
            plain_text_resume = file.read()
        resume_object = Resume(plain_text_resume)
        resume_generator_manager = FacadeManager(secrets['llm_api_key'], style_manager, resume_generator, resume_object, Path("data_folder/output"))
        
        # Run the resume generator manager's functions
        resume_generator_manager.choose_style()
        
        job_application_profile_object = JobApplicationProfile(plain_text_resume)
        
        # Pass resume data for keyword extraction
        parameters['plainTextResumeContent'] = plain_text_resume
        resume_pdf_path = parameters.get('resume_path', '')
        parameters['resume_pdf_path'] = resume_pdf_path if resume_pdf_path and Path(resume_pdf_path).exists() else None
        
        browser = init_browser()
        login_component = AIHawkAuthenticator(browser, secrets['linkedin_email'], secrets['linkedin_password'])
        apply_component = AIHawkJobManager(browser)
        gpt_answerer_component = GPTAnswerer(parameters, secrets['llm_api_key'])
        bot = AIHawkBotFacade(login_component, apply_component)
        bot.set_job_application_profile_and_resume(job_application_profile_object, resume_object)
        bot.set_gpt_answerer_and_resume_generator(gpt_answerer_component, resume_generator_manager)
        bot.set_parameters(parameters)
        bot.start_login()
        if (parameters['collectMode'] == True):
            print('Collecting')
            bot.start_collect_data()
        else:
            print('Applying')
            bot.start_apply()
    except WebDriverException as e:
        logger.error(f"WebDriver error occurred: {e}")
    except Exception as e:
        raise RuntimeError(f"Error running the bot: {str(e)}")


@click.command()
@click.option('--resume', type=click.Path(exists=True, file_okay=True, dir_okay=False, path_type=Path), help="Path to the resume PDF file")
@click.option('--collect', is_flag=True, help="Only collects data job information into data.json file")
def main(collect: False, resume: Path = None):
    try:
        data_folder = Path("data_folder/output").mkdir(parents=True, exist_ok=True)
        data_folder = Path("data_folder")
        secrets_file, config_file, plain_text_resume_file, output_folder = FileManager.validate_data_folder(data_folder)
        
        parameters = ConfigValidator.validate_config(config_file)
        secrets = ConfigValidator.validate_secrets(secrets_file)
        
        # Resume path update prompt (first run + every 30 days)
        if _should_prompt_resume_update():
            prompted_path = _prompt_resume_path(config_file)
            # Re-read config after potential update
            parameters = ConfigValidator.validate_config(config_file)
            if prompted_path:
                parameters['resume_path'] = prompted_path
        else:
            # Use existing resume_path from config
            parameters['resume_path'] = parameters.get('resume_path', '')

        # CLI --resume flag overrides config
        if resume:
            parameters['resume_path'] = str(resume)
        
        parameters['uploads'] = FileManager.file_paths_to_dict(resume, plain_text_resume_file)
        parameters['outputFileDirectory'] = output_folder
        parameters['collectMode'] = collect
        
        create_and_run_bot(parameters, secrets)
    except ConfigError as ce:
        logger.error(f"Configuration error: {str(ce)}")
        logger.error(f"Refer to the configuration guide for troubleshooting: https://github.com/feder-cr/Auto_Jobs_Applier_AIHawk?tab=readme-ov-file#configuration {str(ce)}")

    except FileNotFoundError as fnf:
        logger.error(f"File not found: {str(fnf)}")
        logger.error("Ensure all required files are present in the data folder.")
    except RuntimeError as re:
        logger.error(f"Runtime error: {str(re)}")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {str(e)}")

if __name__ == "__main__":
    main()
