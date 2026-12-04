"""Shared helper every Streamlit page uses to get data from the FastAPI backend.

Pages do:  from api import fetch
(Streamlit adds frontend/ to the import path when you run `streamlit run frontend/app.py`.)
"""

import os

import requests
import streamlit as st

API_URL = os.getenv("F1_API_URL", "http://127.0.0.1:8000")


@st.cache_data(ttl=600)
def api_get(path, **params):
    response = requests.get(f"{API_URL}{path}", params=params, timeout=60)
    response.raise_for_status()
    return response.json()


def fetch(path, **params):
    """Call the API and show a readable error on the page if it fails."""
    try:
        return api_get(path, **params)
    except requests.ConnectionError:
        st.error(
            f"Can't reach the API at {API_URL}. "
            "Start it with: python -m uvicorn main:app --reload"
        )
        st.stop()
    except requests.HTTPError as error:
        try:
            detail = error.response.json().get("detail", str(error))
        except ValueError:
            detail = str(error)
        st.error(detail)
        st.stop()
