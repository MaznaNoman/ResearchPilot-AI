import os
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("OPENALEX_API_KEY")

headers = {
    "Authorization": f"Bearer {API_KEY}"
}