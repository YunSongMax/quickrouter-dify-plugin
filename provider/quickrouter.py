from dify_plugin import ModelProvider
from dify_plugin.errors.model import CredentialsValidateFailedError

from quickrouter_api import QuickRouterError, validate_credentials


class QuickRouterProvider(ModelProvider):
    def validate_provider_credentials(self, credentials: dict) -> None:
        try:
            validate_credentials(credentials)
        except QuickRouterError as error:
            raise CredentialsValidateFailedError(str(error)) from None
