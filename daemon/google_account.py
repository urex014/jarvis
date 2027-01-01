"""Signing in to Google. Each use asks for its own access and keeps its own token, so one can be removed alone."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gideon"
CLIENT_FILE = CONFIG / "google_client.json"


@dataclass
class GoogleAccount:
    name: str  # what the user calls it, such as "Gmail"
    script: str  # what connects it
    scopes: list[str]
    client_file: Path
    token_file: Path
    error: type[Exception]  # raised with the reason, in words for the user
    expired: type[Exception] | None = None  # when only connecting again helps

    def needs_connecting(self) -> Exception:
        return (self.expired or self.error)(f"{self.name} needs connecting again. Run {self.script}.")

    def unreachable(self) -> Exception:
        return self.error(f"{self.name} can't be reached right now.")

    def access_token(self) -> str:
        try:
            credentials = Credentials.from_authorized_user_file(self.token_file)
        except FileNotFoundError as e:
            raise self.error(f"{self.name} isn't connected yet. Run {self.script}.") from e
        except ValueError as e:
            raise self.needs_connecting() from e
        if not credentials.valid:
            try:
                credentials.refresh(Request())
            except RefreshError as e:
                if e.retryable:
                    raise self.unreachable() from e
                raise self.needs_connecting() from e
            except GoogleAuthError as e:
                raise self.unreachable() from e
            self._save(credentials)
        return credentials.token

    def _save(self, credentials: Credentials):
        self.token_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = self.token_file.with_suffix(".new")
        new.unlink(missing_ok=True)
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(credentials.to_json())
        new.replace(self.token_file)

    def connect(self, **options):
        """Opens Google's sign-in page in the browser and keeps the access it gives."""
        from google_auth_oauthlib.flow import InstalledAppFlow

        try:
            kind = next(iter(json.loads(self.client_file.read_text())), None)
        except FileNotFoundError:
            raise self.error(f"Save your Google client file as {self.client_file} first. The README explains how.") from None
        except (ValueError, TypeError):
            kind = None
        if kind != "installed":
            raise self.error(f"{self.client_file} isn't a client file for a desktop app. Create one of the type Desktop app.")

        # Google lets people untick permissions, which the library would otherwise report as a crash.
        os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
        flow = InstalledAppFlow.from_client_secrets_file(self.client_file, self.scopes)
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            authorization_prompt_message="Sign in with Google in your browser. If it didn't open, visit:\n{url}",
            success_message="Gideon is connected. You can close this tab.",
            timeout_seconds=300,
            prompt="consent",  # without this, Google leaves out the lasting token when connecting again
            **options,
        )
        if set(self.scopes) - set(credentials.granted_scopes or self.scopes):
            raise self.error("Gideon needs every permission on Google's page. Run this again and tick them all.")
        self._save(credentials)
