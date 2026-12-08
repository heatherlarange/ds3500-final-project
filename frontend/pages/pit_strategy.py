"""Streamlit page for pit-stop strategy comparison."""

import pandas as pd
import plotly.express as px
import streamlit as st


from api import fetch
import plotly.graph_objects as go

st.title("Ferrari Pit-Stop Strategy")

st.write(
    "Compare tire stints and pit-stop performance between two drivers."
)
seasons = fetch("/seasons")

if not seasons:
    st.info("No races loaded. Run the ETL first.")
    st.stop()

season = st.selectbox("Season", seasons)

events = fetch(f"/seasons/{season}/events")

if not events:
    st.info("No races available for this season.")
    st.stop()

event = st.selectbox(
    "Race",
    events,
    format_func=lambda event: event["event_name"]
)

event_id = event["event_id"]

drivers = fetch(f"/events/{event_id}/drivers")

drivers = [
    driver for driver in drivers
    if driver["team_id"] == "ferrari"
]

if len(drivers) < 2:
    st.info("Not enough drivers available for comparison.")
    st.stop()

driver_names = {}

for driver in drivers:
    driver_names[driver["driver_id"]] = driver["name"]

col1, col2 = st.columns(2)

with col1:
    driver_1 = st.selectbox(
        "Driver 1",
        list(driver_names),
        format_func=lambda driver: driver_names[driver]
    )

with col2:
    driver_2 = st.selectbox(
        "Driver 2",
        list(driver_names),
        index=1 if len(driver_names) > 1 else 0,
        format_func=lambda driver: driver_names[driver]
    )

if driver_1 == driver_2:
    st.warning("Select two different drivers.")
    st.stop()

data = fetch(
    f"/strategy/{event_id}",
    driver_1=driver_1,
    driver_2=driver_2
)

stints = pd.DataFrame(data["stints"])
pit_stops = pd.DataFrame(data["pit_stops"])
summary = pd.DataFrame(
    data["summary"],
    columns=[
        "driver_id",
        "total_stops",
        "timed_stops",
        "total_pit_time_s",
        "avg_pit_time_s"
    ]
)

st.subheader("Tire Strategy Timeline")

tire_colors = {
    "SOFT": "#FF3333",
    "MEDIUM": "#FFD700",
    "HARD": "#FFFFFF",
    "INTERMEDIATE": "#39B54A",
    "WET": "#3399FF"
}

fig = go.Figure()

for _, stint in stints.iterrows():

    fig.add_trace(go.Bar(
        x=[stint["lap_count"]],
        y=[driver_names[stint["driver_id"]]],
        base=[stint["start_lap"] - 1],
        orientation="h",
        marker_color=tire_colors.get(
            stint["compound"], "#808080"
        ),
        marker_line_color="#555555",
        marker_line_width=1,
        name=stint["compound"],
        text=f'{stint["compound"]} ({stint["lap_count"]} laps)',
        textposition="inside",
        textfont_color="black",
        showlegend=False
    ))

fig.update_layout(
    barmode="overlay",
    xaxis_title="Race Laps",
    yaxis_title="Driver",
    height=300
)

st.plotly_chart(fig, use_container_width=True)

stint_table = stints.drop(columns=["event_id"]).copy()
stint_table["driver_id"] = stint_table["driver_id"].map(driver_names)
stint_table = stint_table.rename(columns={"driver_id": "Driver"})
st.dataframe(stint_table, hide_index=True)

st.subheader("Pit Stop Comparison")

if pit_stops.empty:
    st.info("No pit stops recorded.")

else:
    pit_stops["driver"] = pit_stops["driver_id"].map(driver_names)

    fig = px.bar(
        pit_stops,
        x="stop_number",
        y="duration_s",
        color="driver",
        barmode="group",
        hover_data=["lap", "compound_before", "compound_after"],
        labels={
            "stop_number": "Pit Stop Number",
            "duration_s": "Pit-Lane Time (Seconds)",
            "driver": "Driver"
        }
    )

    fig.update_xaxes(dtick=1)

    st.plotly_chart(fig, use_container_width=True)

    st.dataframe(
        pit_stops.drop(columns=["event_id", "driver_id"]),
        hide_index=True
    )

st.subheader("Strategy Summary")

col1, col2 = st.columns(2)

for column, driver in zip([col1, col2], [driver_1, driver_2]):

    with column:

        st.markdown(f"### {driver_names[driver]}")

        stats = summary[summary["driver_id"] == driver]

        if stats.empty:
            st.info("No pit-stop statistics recorded.")
            continue

        row = stats.iloc[0]

        st.metric("Total Pit Stops", int(row["total_stops"]))

        total = row["total_pit_time_s"]
        average = row["avg_pit_time_s"]

        st.metric(
            "Total Recorded Pit-Lane Time",
            f"{total:.2f}s" if pd.notna(total) else "N/A"
        )

        st.metric(
            "Average Pit-Lane Time",
            f"{average:.2f}s" if pd.notna(average) else "N/A"
        )

        st.caption(
            f'Timed stops: {row["timed_stops"]}/{row["total_stops"]}'
        )
        
        
st.subheader("Average Stint Lap Time")

stints["driver"] = stints["driver_id"].map(driver_names)

fig = px.bar(
    stints,
    x="stint_number",
    y="avg_lap_time_s",
    color="driver",
    barmode="group",
    hover_data=["compound", "lap_count"],
    labels={
        "stint_number": "Tire Stint",
        "avg_lap_time_s": "Average Lap Time (Seconds)",
        "driver": "Driver"
    }
)

fig.update_xaxes(dtick=1)

st.plotly_chart(fig, use_container_width=True)

st.caption(
    "Average lap times exclude the opening lap and pit-in/out laps. "
    "OpenF1 data may include safety car laps."
)

