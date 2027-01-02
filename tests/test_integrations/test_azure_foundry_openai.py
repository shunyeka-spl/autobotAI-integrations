from autobotAI_integrations.integrations.azure_foundry_openai import AzureOpenAIService


def test_azure_foundry_openai_test_model_is_required():
    forms = AzureOpenAIService.get_forms()
    test_model_field = next(
        field for field in forms["children"] if field["name"] == "test_model"
    )
    assert test_model_field["required"] is True
