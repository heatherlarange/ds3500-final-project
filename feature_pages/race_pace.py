"""Race Pace page: compare two drivers head to head. (Just the UI, the math lives in race_pace.py)"""

import fastf1
import pandas as pd
import plotly.express as px
import streamlit as st

from src.features.race_pace import (
    head_to_head,
    load_laps_from_fastf1,
    pace_summary,
    race_gap_pct,
)

st.title("Race Pace: Head to Head")


# st.cache_data means Streamlit remembers the result, so we don't
# reload the same race every time someone clicks a dropdown
@st.cache_data
def get_races(year):
    schedule = fastf1.get_event_schedule(year, include_testing=False)
    return schedule["EventName"].tolist()


@st.cache_data
def get_laps(year, race):
    return load_laps_from_fastf1(year, race)


# ---- Choose the season and race ----
# Starting at 2018 since that's the first year FastF1 has full lap data
year = st.selectbox("Season", list(range(2025, 2017, -1)))
race = st.selectbox("Race", get_races(year))

with st.spinner("Loading race data (first load can take a minute)..."):
    laps = get_laps(year, race)

# ---- Choose the two drivers ----
# Side by side so it looks like a matchup
drivers = sorted(laps["driver"].unique())
col1, col2 = st.columns(2)
driver_1 = col1.selectbox("Driver 1", drivers, index=0)
driver_2 = col2.selectbox("Driver 2", drivers, index=min(1, len(drivers) - 1))

# Comparing someone to themselves doesn't make sense, so stop here
if driver_1 == driver_2:
    st.warning("Pick two different drivers.")
    st.stop()

h2h = head_to_head(laps, driver_1, driver_2)
summary = pace_summary(h2h, driver_1, driver_2)

# ---- The main answer: how big was the gap? ----
st.metric(
    "Average gap (median clean lap)",
    f"{summary['gap_s']:.3f} s/lap",
    help="Excludes lap 1, pit laps, safety car/VSC laps, and big outliers.",
)
st.write(f"**{summary['faster']}** was faster on clean laps.")

# ---- Chart 1: lap times through the race ----
# Lower on the chart = faster lap
st.subheader("Lap-by-lap times")
fig_line = px.line(
    h2h, x="lap_number", y="lap_time_s", color="driver", markers=True,
    labels={"lap_number": "Lap", "lap_time_s": "Lap time (s)", "driver": "Driver"},
)
st.plotly_chart(fig_line, use_container_width=True)

# ---- Chart 2: how consistent each driver was ----
# A tighter box means their lap times were more consistent
st.subheader("Lap time distribution")
fig_box = px.box(
    h2h, x="driver", y="lap_time_s", color="driver",
    labels={"lap_time_s": "Lap time (s)", "driver": "Driver"},
)
st.plotly_chart(fig_box, use_container_width=True)

with st.expander("Summary table"):
    st.dataframe(summary["stats"].round(3))

# ---- Season trend: the gap at every race, not just one ----
st.header(f"Season trend: {driver_1} vs {driver_2}, {year}")
st.caption(
    "The gap at every race of the season, as a % of lap time so short and "
    "long tracks count equally. The first load can take 15–20 minutes."
)

# Behind a checkbox so the page doesn't try to load 24 races every time it opens
if st.checkbox("Load the whole season"):
    races = get_races(year)
    rows = []
    progress = st.progress(0.0, text="Loading races...")

    for i, race_name in enumerate(races):
        # Some races might not have happened yet or have missing data,
        # so if one breaks we just skip it instead of crashing the page
        try:
            gap = race_gap_pct(get_laps(year, race_name), driver_1, driver_2)
        except Exception:
            gap = None
        if gap is not None:
            rows.append({
                "race": race_name,
                "gap_pct": gap,
                "faster": driver_1 if gap > 0 else driver_2,
            })
        progress.progress((i + 1) / len(races), text=f"Loaded {race_name}")

    progress.empty()

    if not rows:
        st.info("No races found where both drivers have clean laps.")
    else:
        season = pd.DataFrame(rows)

        # One bar per race, colored by whoever was faster that weekend
        fig_season = px.bar(
            season, x="race", y="gap_pct", color="faster",
            labels={"race": "Race", "gap_pct": f"Gap (%) — above 0 = {driver_1} faster",
                    "faster": "Faster driver"},
        )
        fig_season.add_hline(y=0, line_color="gray")  # the "dead even" line
        st.plotly_chart(fig_season, use_container_width=True)

        # Quick scoreboard under the chart
        wins = (season["gap_pct"] > 0).sum()
        st.write(
            f"**{driver_1}** was faster at {wins} of {len(season)} races; "
            f"**{driver_2}** at {len(season) - wins}."
        )