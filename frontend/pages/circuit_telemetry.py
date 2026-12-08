import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from api import driver_names, fetch

DRIVER_COLORS = ("#0072B2", "#D55E00")
BRAKE_COLOR = "#00796B"
UNITS = {
    "Metric": ("km/h", "m", 1, 1),
    "Imperial": ("mph", "ft", 0.621371, 3.28084),
}
SESSION_LABELS = {"Q": "Qualifying", "R": "Race"}


# Display: keep both maps on the same speed scale and coordinate axes.
def show_circuit(laps, speed_unit):
    low = min(samples["speed"].min() for _, samples in laps)
    high = max(samples["speed"].max() for _, samples in laps)
    figure, axes = plt.subplots(
        1, 2, figsize=(9, 4), sharex=True, sharey=True, constrained_layout=True,
    )
    for axis, (driver, samples), color in zip(axes, laps, DRIVER_COLORS):
        axis.plot(samples["x"], samples["y"], color="#D1D5DB", linewidth=3)
        points = axis.scatter(
            samples["x"], samples["y"], c=samples["speed"], cmap="inferno",
            vmin=low, vmax=high, s=13, zorder=2,
        )
        braking = samples[samples["brake"] == 1]
        axis.scatter(
            braking["x"], braking["y"], s=27, facecolors="none",
            edgecolors=BRAKE_COLOR, linewidths=0.9, zorder=3,
        )
        axis.set_title(driver, color=color, fontweight="bold")
        axis.set_aspect("equal")
        axis.set_axis_off()
    figure.colorbar(points, ax=axes, label=f"Speed ({speed_unit})", shrink=0.8)
    st.pyplot(figure)
    plt.close(figure)
    st.caption("Teal rings mark samples where the brake was applied.")


# Compare speed and recorded brake activation on a common distance axis.
def show_speed_and_braking(laps, speed_unit, distance_unit):
    figure, (speed_axis, brake_axis) = plt.subplots(
        2, 1, figsize=(9, 5), sharex=True, height_ratios=[4, 1],
        constrained_layout=True,
    )
    for index, ((driver, samples), color) in enumerate(zip(laps, DRIVER_COLORS)):
        speed_axis.plot(samples["distance"], samples["speed"], color=color, label=driver)
        braking = samples[samples["brake"] == 1]
        brake_axis.scatter(
            braking["distance"], [index] * len(braking), color=color, marker="|", s=160,
        )
    speed_axis.set_ylabel(f"Speed ({speed_unit})")
    speed_axis.legend()
    speed_axis.grid(alpha=0.2)
    brake_axis.set_yticks([0, 1], [driver for driver, _ in laps])
    brake_axis.set_ylim(1.5, -0.5)
    brake_axis.set_title("Brake applied", loc="left")
    brake_axis.set_xlabel(f"Distance around lap ({distance_unit})")
    brake_axis.grid(axis="x", alpha=0.2)
    st.pyplot(figure)
    plt.close(figure)


def session_label(session):
    kind = SESSION_LABELS[session["session_type"]]
    return f"{session['season']} {session['event_name']} · {kind}"


def render():
    st.title("Ferrari Circuit Speed and Braking")
    sessions = [session for session in fetch("/telemetry/sessions") if session["session_type"] == "R"]
    if not sessions:
        st.info("No Ferrari race telemetry is loaded yet. See the demo instructions in the README.")
        return

    session = st.selectbox("Event and session", sessions, format_func=session_label)
    if session["circuit_name"]:
        st.caption(session["circuit_name"])
    result = fetch(
        f"/telemetry/{session['event_id']}/traces", session_type=session["session_type"]
    )
    drivers = {trace["driver_id"]: trace for trace in result["drivers"]}
    if len(drivers) < 2:
        st.info("This session needs usable telemetry from two Ferrari drivers.")
        return

    names = driver_names(session["event_id"])
    codes = {driver_id: names.get(driver_id, trace["driver_code"])
             for driver_id, trace in drivers.items()}
    left, right = st.columns(2)
    first = left.selectbox("Driver 1", list(drivers), format_func=codes.get)
    second = right.selectbox(
        "Driver 2", [driver for driver in drivers if driver != first], format_func=codes.get,
    )
    units = st.radio("Display units", list(UNITS), horizontal=True)
    speed_unit, distance_unit, speed_factor, distance_factor = UNITS[units]
    laps = []
    summary = []
    for driver_id in (first, second):
        trace = drivers[driver_id]
        samples = pd.DataFrame(trace["samples"])
        samples["speed"] = samples["speed_kph"] * speed_factor
        samples["distance"] = samples["distance_m"] * distance_factor
        laps.append((codes[driver_id], samples))
        row = {
            "Driver": codes[driver_id],
            f"Peak recorded speed ({speed_unit})": round(trace["peak_speed_kph"] * speed_factor, 1),
        }
        if session["session_type"] == "Q":
            best = trace["qualifying_best_s"]
            row["Best qualifying time (s)"] = round(best, 3) if best is not None else None
        summary.append(row)

    st.dataframe(pd.DataFrame(summary), hide_index=True)
    st.caption("Each trace shows the driver's fastest recorded race lap.")
    st.subheader("Speed around the circuit")
    show_circuit(laps, speed_unit)
    st.subheader("Speed and braking by distance")
    show_speed_and_braking(laps, speed_unit, distance_unit)
    st.caption("Lap distance is estimated. Small differences in brake position are approximate.")
    st.markdown(
        "[OpenF1 telemetry documentation](https://openf1.org/docs/) · "
        "[FastF1 speed map inspiration]"
        "(https://docs.fastf1.dev/gen_modules/examples_gallery/telemetry/plot_speed_on_track.html)"
    )


render()
