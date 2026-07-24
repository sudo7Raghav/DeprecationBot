"""A file with no OpenAI usage at all."""
import json


def main():
    data = {"hello": "world"}
    return json.dumps(data)