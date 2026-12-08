"""Home page for the team's F1 analysis tools."""

import streamlit as st

st.set_page_config(page_title="F1 Race Analysis")
st.title("F1 Race Analysis")
st.page_link("pages/race_pace.py", label="Race Pace")
st.page_link("pages/pit_strategy.py", label="Pit Stop Strategy")
st.page_link("pages/circuit_telemetry.py", label="Circuit Speed and Braking")
st.page_link("pages/tire_degradation.py", label="Tire Degradation")