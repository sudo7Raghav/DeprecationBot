"""A file with a variable named `client` that is NOT an OpenAI client."""


class FakeSDK:
    class beta:
        class threads:
            @staticmethod
            def create():
                return {"id": "not_openai"}


client = FakeSDK()
thread = client.beta.threads.create()
print(thread)