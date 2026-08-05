import random
import time

from selenium.common.exceptions import NoSuchElementException, TimeoutException, NoAlertPresentException, TimeoutException, UnexpectedAlertPresentException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from loguru import logger


class AIHawkAuthenticator:

    def __init__(self, driver=None, email=None, password=None):
        self.driver = driver
        self.email = email
        self.password = password
        logger.debug(f"AIHawkAuthenticator initialized with driver: {driver}")

    def start(self) -> bool:
        logger.info("Starting Chrome browser to log in to AIHawk.")
        if self.is_logged_in():
            logger.info("User is already logged in. Skipping login process.")
            return True
        
        if not self.email or not self.password:
            logger.error("Email or password not provided. Cannot proceed with automatic login.")
            raise ValueError("Email and password must be provided in secrets.yaml for automatic login.")
        
        login_success = self.handle_login()
        if login_success:
            logger.info("Login completed successfully.")
        else:
            logger.error("Login failed. Cannot proceed with job application.")
            raise RuntimeError("Login failed. Please check your credentials and try again.")
        return login_success

    def handle_login(self) -> bool:
        logger.info("Navigating to the LinkedIn login page...")
        self.driver.get("https://www.linkedin.com/login")
        
        # LinkedIn's JS-heavy page needs time to render
        time.sleep(5)

        # Check for visible email field
        try:
            WebDriverWait(self.driver, 20).until(
                lambda d: len([e for e in d.find_elements(By.CSS_SELECTOR, "input[type='email'], input[autocomplete='username'], #username") if e.is_displayed()]) > 0
            )
            logger.debug("Login page loaded successfully.")
        except TimeoutException:
            logger.error("Login page did not load properly. Aborting login.")
            return False

        try:
            # Get the VISIBLE email field (LinkedIn has duplicate hidden fields)
            username_field = None
            for el in self.driver.find_elements(By.CSS_SELECTOR, "input[type='email'], input[autocomplete='username'], #username"):
                if el.is_displayed():
                    username_field = el
                    break
            if not username_field:
                logger.error("No visible username field found.")
                return False
            username_field.clear()
            username_field.send_keys(self.email)
            logger.debug(f"Entered username: {self.email}")

            # Get the VISIBLE password field
            password_field = None
            for el in self.driver.find_elements(By.CSS_SELECTOR, "input[type='password'], #password"):
                if el.is_displayed():
                    password_field = el
                    break
            if not password_field:
                logger.error("No visible password field found.")
                return False
            password_field.clear()
            password_field.send_keys(self.password)
            logger.debug("Entered password.")

            # LinkedIn no longer uses <form> or button[type='submit']
            # The sign-in button is a <button> with text "Sign in"
            sign_in_button = None
            for btn in self.driver.find_elements(By.TAG_NAME, 'button'):
                if btn.is_displayed() and btn.text.strip().lower() == 'sign in':
                    sign_in_button = btn
                    break
            if not sign_in_button:
                logger.error("Could not find 'Sign in' button.")
                return False
            sign_in_button.click()
            logger.info("Clicked sign in button, waiting for login to complete...")

            time.sleep(3)

            if self.handle_security_check():
                return self.is_logged_in()
            return False

        except NoSuchElementException as e:
            logger.error(f"Could not log in to LinkedIn. Element not found: {e}")
            return False
        except TimeoutException:
            logger.error("Login form not found. Aborting login.")
            return False

    def enter_credentials(self):
        return self.handle_login()


    def handle_security_check(self) -> bool:
        try:
            logger.debug("Handling security check...")
            WebDriverWait(self.driver, 10).until(
                EC.url_contains('https://www.linkedin.com/checkpoint/challengesV2/')
            )
            logger.warning("Security checkpoint detected. Please complete the challenge.")
            WebDriverWait(self.driver, 300).until(
                EC.url_contains('https://www.linkedin.com/feed/')
            )
            logger.info("Security check completed")
            return True
        except TimeoutException:
            logger.debug("No security checkpoint detected, proceeding with login verification.")
            return True

    def is_logged_in(self) -> bool:
        try:
            self.driver.get('https://www.linkedin.com/feed')
            logger.debug("Checking if user is logged in...")
            
            WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, '.global-nav'))
            )
            
            if 'login' in self.driver.current_url:
                logger.debug("Redirected to login page. User is not logged in.")
                return False
            
            buttons = self.driver.find_elements(By.CLASS_NAME, 'share-box-feed-entry__trigger')
            logger.debug(f"Found {len(buttons)} 'Start a post' buttons")

            for i, button in enumerate(buttons):
                logger.debug(f"Button {i + 1} text: {button.text.strip()}")

            if any(button.text.strip().lower() == 'start a post' for button in buttons):
                logger.info("Found 'Start a post' button indicating user is logged in.")
                return True

            profile_img_elements = self.driver.find_elements(By.XPATH, "//img[contains(@alt, 'Photo of')]")
            if profile_img_elements:
                logger.info("Profile image found. Assuming user is logged in.")
                return True

            nav_elements = self.driver.find_elements(By.CSS_SELECTOR, '.global-nav__me')
            if nav_elements:
                logger.info("Navigation element found. Assuming user is logged in.")
                return True

            logger.info("Did not find 'Start a post' button or profile image. User might not be logged in.")
            return False

        except TimeoutException:
            logger.error("Page elements took too long to load or were not found.")
            return False