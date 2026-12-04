"""Race Pace page: compare two drivers head to head.

UI only: data comes from the API (src/routes/race_pace.py),
the math lives in analysis/race_pace.py.
"""

import pandas as pd
import plotly.express as px
import streamlit as st

from api import fetch

st.title("Race Pace: Head to Head")

# ---- Choose the season and race ----
# Only seasons that have been loaded into the database by the ETL
seasons = fetch("/seasons")
if not seasons:
    st.info("No races in the database yet. Run: python -m etl.load_data --season 2024 --round 1")
    st.stop()

year = st.selectbox("Season", seasons)
events = fetch(f"/seasons/{year}/events")
event = st.selectbox("Race", events, format_func=lambda e: e["event_name"])
event_id = event["event_id"]

# ---- Choose the two drivers ----
# The API gives Jolpica ids ('leclerc'); show the 3-letter code ('LEC') instead
drivers = fetch(f"/events/{event_id}/drivers")
code = {d["driver_id"]: d["code"] or d["driver_id"] for d in drivers}
driver_ids = list(code)

# Side by side so it looks like a matchup
col1, col2 = st.columns(2)
driver_1 = col1.selectbox("Driver 1", driver_ids, index=0, format_func=code.get)
driver_2 = col2.selectbox(
    "Driver 2", driver_ids, index=min(1, len(driver_ids) - 1), format_func=code.get
)

# Comparing someone to themselves doesn't make sense, so stop here
if driver_1 == driver_2:
    st.warning("Pick two different drivers.")
    st.stop()

laps = fetch(f"/race-pace/{event_id}/laps", driver_1=driver_1, driver_2=driver_2)
summary = fetch(f"/race-pace/{event_id}/summary", driver_1=driver_1, driver_2=driver_2)

h2h = pd.DataFrame(laps["laps"])
h2h["driver"] = h2h["driver"].map(code)

# ---- The main answer: how big was the gap? ----
st.metric(
    "Average gap (median clean lap)",
    f"{summary['gap_s']:.3f} s/lap",
    help="Excludes lap 1, pit laps, safety car/VSC laps, and big outliers.",
)
st.write(f"**{code[summary['faster']]}** was faster on clean laps.")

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
    stats = pd.DataFrame(summary["stats"])
    stats["driver"] = stats["driver"].map(code)
    st.dataframe(stats, hide_index=True)

# ---- Season trend: the gap at every race, not just one ----
st.header(f"Season trend: {code[driver_1]} vs {code[driver_2]}, {year}")
st.caption(
    "The gap at every race loaded for this season, as a % of lap time "
    "so short and long tracks count equally."
)

# Behind a checkbox so the page doesn't compute the whole season every time it opens
if st.checkbox("Show the whole season"):
    season = pd.DataFrame(
        fetch(f"/race-pace/season/{year}", driver_1=driver_1, driver_2=driver_2)["races"]
    )

    if season.empty:
        st.info("No races found where both drivers have clean laps.")
    else:
        season["faster"] = season["faster"].map(code)

        # One bar per race, colored by whoever was faster that weekend
        fig_season = px.bar(
            season, x="race", y="gap_pct", color="faster",
            labels={
                "race": "Race",
                "gap_pct": f"Gap (%) — above 0 = {code[driver_1]} faster",
                "faster": "Faster driver",
            },
        )
        fig_season.add_hline(y=0, line_color="gray")  # the "dead even" line
        st.plotly_chart(fig_season, use_container_width=True)

        # Quick scoreboard under the chart
        wins = (season["gap_pct"] > 0).sum()
        st.write(
            f"**{code[driver_1]}** was faster at {wins} of {len(season)} races; "
            f"**{code[driver_2]}** at {len(season) - wins}."
        )
