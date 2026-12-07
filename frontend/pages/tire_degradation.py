"""Tire Degradation page: how fast each compound wore, and Ferrari vs its rivals.

UI only: data comes from the API (src/routes/degradation.py),
the model lives in analysis/degradation.py.
"""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from api import fetch

# Pirelli colors (HARD is gray instead of white so it shows on a light background)
COMPOUND_COLORS = {
    "SOFT": "#DA291C", "MEDIUM": "#FFD12E", "HARD": "#9B9B9B",
    "HYPERSOFT": "#FEB4C3", "ULTRASOFT": "#B24BA7", "SUPERSOFT": "#DA291C", "SUPERHARD": "#FD7D3C",
}
TEAM = "ferrari"

st.title("Tire Degradation")
st.caption(
    "For every stint we fit a line of lap time against tyre age; the slope is seconds "
    "lost per lap. Lap times are fuel-corrected with an assumed fuel effect, because "
    "teams don't publish fuel loads, so rates are estimates."
)

# ---- Choose the season and race ----
seasons = fetch("/seasons")
if not seasons:
    st.info("No races in the database yet. Run: python -m etl.load_data --season 2024 --round 1")
    st.stop()

year = st.selectbox("Season", seasons)
events = fetch(f"/seasons/{year}/events")
event = st.selectbox("Race", events, format_func=lambda e: e["event_name"])
event_id = event["event_id"]

summary = fetch(f"/degradation/{event_id}/summary", team=TEAM)
compounds = pd.DataFrame(summary["compounds"])
teams = pd.DataFrame(summary["teams"])

# ---- Which compound degraded fastest at this circuit? ----
st.header(f"Compounds at {event['circuit_name'] or event['event_name']}")
if compounds.empty:
    st.info("Not enough clean stints to fit at this race (e.g. a wet race).")
    st.stop()

worst = compounds.iloc[0]
st.metric("Fastest-degrading compound", worst["compound"],
          f"{worst['median_deg_s_per_lap']:.3f} s/lap", delta_color="off")
fig_comp = px.bar(
    compounds, x="compound", y="median_deg_s_per_lap", color="compound",
    color_discrete_map=COMPOUND_COLORS, hover_data=["stints", "laps"],
    labels={"compound": "Compound", "median_deg_s_per_lap": "Median degradation (s/lap)"},
)
st.plotly_chart(fig_comp, use_container_width=True)

# ---- Ferrari vs rivals ----
st.header("Ferrari vs rivals")
fig_teams = px.bar(
    teams, x="team_name", y="median_deg_s_per_lap", color="compound", barmode="group",
    color_discrete_map=COMPOUND_COLORS,
    labels={"team_name": "Team", "median_deg_s_per_lap": "Median degradation (s/lap)"},
)
st.plotly_chart(fig_teams, use_container_width=True)

ferrari = teams[teams["is_focus_team"]]
for _, row in ferrari.iterrows():
    better = row["vs_field_s_per_lap"] < 0
    st.write(
        f"**{row['compound']}**: Ferrari lost {row['median_deg_s_per_lap']:.3f} s/lap vs a field "
        f"median of {row['field_median_s_per_lap']:.3f}, "
        f"**{'better' if better else 'worse'}** by {abs(row['vs_field_s_per_lap']):.3f} s/lap."
    )

# ---- The model itself: scatter + fitted lines for one driver ----
st.header("Stint regressions")
drivers = fetch(f"/events/{event_id}/drivers")
code = {d["driver_id"]: d["code"] or d["driver_id"] for d in drivers}
driver_id = st.selectbox("Driver", list(code), format_func=code.get)
corrected = st.toggle("Fuel-corrected lap times", value=True)

data = fetch(f"/degradation/{event_id}/laps", driver_id=driver_id)
laps = pd.DataFrame(data["laps"])
fits = pd.DataFrame(data["fits"])

if laps.empty:
    st.info("No clean laps for this driver.")
else:
    y = "corrected_lap_time_s" if corrected else "lap_time_s"
    laps["stint_label"] = "Stint " + laps["stint"].astype(int).astype(str) + " (" + laps["compound"] + ")"
    fig = px.scatter(
        laps, x="tyre_life", y=y, color="compound", symbol="stint_label",
        color_discrete_map=COMPOUND_COLORS, hover_data=["lap_number"],
        labels={"tyre_life": "Tyre age (laps)", y: "Lap time (s)", "stint_label": "Stint"},
    )
    # Draw each stint's fitted line (fits are on corrected times, so only when corrected)
    if corrected:
        for _, fit in fits.iterrows():
            stint = laps[laps["stint"] == fit["stint_number"]]
            if stint.empty:
                continue
            x = [stint["tyre_life"].min(), stint["tyre_life"].max()]
            fig.add_trace(go.Scatter(
                x=x, y=[fit["intercept_s"] + fit["deg_rate_s_per_lap"] * v for v in x],
                mode="lines", line=dict(color=COMPOUND_COLORS.get(fit["compound"], "black"), width=3),
                name=f"Fit stint {fit['stint_number']}: {fit['deg_rate_s_per_lap']:+.3f} s/lap",
            ))
    st.plotly_chart(fig, use_container_width=True)

    if not fits.empty:
        st.dataframe(
            fits[["stint_number", "compound", "deg_rate_s_per_lap", "r_squared", "n_laps"]],
            hide_index=True,
        )

# ---- Season trend ----
st.header(f"Ferrari vs rivals across {year}")
if st.checkbox("Show the whole season"):
    season = pd.DataFrame(fetch(f"/degradation/season/{year}", team=TEAM)["races"])
    if season.empty:
        st.info("No races where both Ferrari and rivals have fitted stints.")
    else:
        fig_season = px.bar(
            season, x="race", y="gap_s_per_lap", color="compound", barmode="group",
            color_discrete_map=COMPOUND_COLORS,
            labels={"race": "Race", "gap_s_per_lap": "Ferrari − rivals (s/lap), below 0 = better"},
        )
        fig_season.add_hline(y=0, line_color="gray")
        st.plotly_chart(fig_season, use_container_width=True)