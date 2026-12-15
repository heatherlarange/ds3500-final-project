# ds3500-final-project

# F1 Ferrari Race Analysis — DS3500 Final Project

An interactive visualization app for analyzing Ferrari's 2024 Formula 1 season (rounds 1–10).
Users pick a season, race, team or driver in a Streamlit interface. The interface sends HTTP
requests to a FastAPI backend, which reads cleaned race data from SQLite, runs the analysis, caches the response, and returns JSON for the charts.

## Team and Features

| Member | Feature | Branch | Page | Tests |
|---|---|---|---|---|
| Naa Agowah Codjoe | Race Pace and Driver Comparison | `driver-pace-comparison`, `feature/naa-race-pace-tests` | `frontend/pages/race_pace.py` | `tests/test_race_pace.py` |
| Liam Steele | Pit-Stop Strategy Analysis | _[branch]_ | `frontend/pages/pit_strategy.py` | `tests/test_strategy.py` |
| Heather LaRange | Tire Degradation Model | `feature/heather` | `frontend/pages/tire_degradation.py` | `tests/test_degradation.py` |
| Zihao Guo | Circuit Telemetry | `zihao-race-telemetry` | `frontend/pages/circuit_telemetry.py` | `tests/test_telemetry.py` |

## Architecture
```
OpenF1 + Jolpica APIs ─► etl/load_openf1.py ─► data_pipeline/ (MP1 clean + report) ─► data/f1.db (SQLite)

frontend/pages ─► frontend/api.py ─HTTP─► main.py / src/routes ─► src/cache ─► src/storage (SQL)
└─► analysis/ (calculations)
```

| Layer | Folder | Builds on |
|---|---|---|
| Validation and cleaning | `data_pipeline/`, `config/pipeline.yaml` | MP1 |
| API requests, responses, logging, errors | `main.py`, `src/models.py`, `src/middleware.py` | MP2 |
| SQLite storage, SQL, caching | `src/database.py`, `src/storage.py`, `src/cache.py` | MP3 |
| Feature analysis (no SQL, no web code) | `analysis/` | Final project |
| Interface | `frontend/` | Final project |

```
ds3500-final-project/
├── main.py                  # FastAPI app: shared endpoints + each feature's router
├── requirements.txt
├── etl/
│   ├── schema.sql           # all table definitions
│   ├── load_openf1.py       # main loader: OpenF1 (laps, stints, telemetry) + Jolpica (results)
│   └── load_data.py         # older FastF1 loader (shared helpers)
├── config/pipeline.yaml     # MP1 cleaning rules
├── data_pipeline/           # MP1 validate → clean → report
├── src/
│   ├── database.py          # SQLite connection + schema
│   ├── storage.py           # F1Storage: all SQL queries
│   ├── cache.py             # F1Cache: FakeRedis response cache (10-minute TTL)
│   ├── deps.py              # shared storage + cache instances
│   ├── models.py            # Pydantic models
│   ├── middleware.py        # request ID, timing, logging, clean 500s
│   └── routes/              # one router per feature
│       ├── race_pace.py
│       ├── strategy.py
│       ├── degradation.py
│       └── telemetry.py
├── analysis/                # one module per feature
│   ├── race_pace.py
│   ├── strategy.py
│   ├── degradation.py
│   └── telemetry.py
├── frontend/
│   ├── app.py               # home page with links to every feature
│   ├── api.py               # fetch() helper + driver_names()
│   └── pages/               # one Streamlit page per feature
├── tests/                   # pytest: unit tests + API tests with a temporary database
└── data/                    # gitignored; built locally by the ETL (f1.db)
```

## Setup

Requires **Python 3.12**

py -3.12 -m venv .venv
.venv\Scripts\activate            
python -m pip install -r requirements.txt

The database is not committed to the repository. We have to build it from the OpenF1 and Jolpica APIs:
races, laps, stints, results and every feature's precomputed tables
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10

This creates data/f1.db. We use only the first 10 rounds of 2024 to keep load time and
database size manageable for the demo.

## To Run
### terminal 1: API
python -m uvicorn main:app --reload

### terminal 2: interface
streamlit run frontend/app.py

### tests
python -m pytest tests/ -v

## Caching
- Every feature endpoint's JSON response is stored in F1Cache (FakeRedis).
- Keys: <feature>:<endpoint>:<parameters>, e.g. degradation:summary:3:ferrari. Each key includes every parameter that changes the result, so different requests never share an entry. Repeated requests with the same parameters return the cached response.
- Expiry: the app only reads data and never changes it, so entries expire after a 10-minute TTL. Errors such as 404s are never cached. The frontend also caches API responses for 10 minutes with st.cache_data.
- After reloading data: restart both servers to clear the caches immediately.

## Race Pace Comparison — Naa Agowah Codjoe

The Race Pace and Driver Comparison feature allows users to analyze and compare the performance of two Formula 1 drivers during a selected race and across the 2024 season. The goal is to provide a more representative comparison of driver performance by removing laps that may distort the results, such as pit stops, opening laps, safety car periods when identifiable, and unusually slow laps.

Rather than relying only on finishing positions or fastest laps, this feature uses median lap times to evaluate consistent race pace and determine which driver performed better based on the retained laps.


### Features
- Head-to-head driver lap time comparison.
- Mean and median lap time analysis.
- Identification of the faster driver and the pace difference in seconds.
- Filtering of pit laps, opening laps, and unusually slow laps.
- Percentage-based race pace comparison across circuits.

### Implementation
- `analysis/race_pace.py`: Race pace analysis and data filtering.
- `src/routes/race_pace.py`: FastAPI integration.
- `frontend/pages/race_pace.py`: Interactive driver comparison.
- `tests/test_race_pace.py`: Unit testing.

### Testing

Run the race pace unit test:

    python -m pytest tests/test_race_pace.py -v

The test verifies that the correct driver is identified as faster and that the median lap time difference is calculated accurately.

Test result: 1 passed.

### Limitations
- Fuel load, tire wear, traffic, and weather may affect lap times.
- The 7% slow-lap threshold is an approximation.
- Safety car filtering depends on available track-status data.
- Analysis is limited to the first 10 races of the 2024 season.

### Pull Request
- [Race Pace Testing and Documentation — PR #24](https://github.com/heatherlarange/ds3500-final-project/pull/24)



## Tire Degradation Model — Heather LaRange
Measures how quickly each tyre compound loses performance. For every stint, the model fits a linear regression of fuel-corrected lap time against tyre age. The slope is the
degradation rate in seconds per lap. Rates are then compared across compounds and teams,
with Ferrari compared against the field.

### Features
- Compound comparison: median degradation rate for Soft, Medium and Hard at the selected race. A higher bar means the tyre gets slower faster.
- Ferrari vs rivals: median degradation rate by team, plus Ferrari's gap to the field median. A negative gap means Ferrari degrades its tyres less than the field.
- Stint regressions: for a chosen driver, a scatter plot of every clean lap with each stint's fitted line. Fuel correction can be toggled on or off. A table lists each fit's slope, intercept, R² and lap count.
- Season trend: Ferrari's degradation gap to the field at each race of the season.

### How the Model Works (analysis/degradation.py)
- Clean laps (clean_stint_laps). The model keeps only laps that reflect tyre wear. It removes: lap 1, pit in-laps and out-laps, laps on intermediate or wet tyres, laps flagged inaccurate, safety car and virtual safety car laps, laps more than 7% slower than the stint median (traffic and mistakes)
- Fuel correction (fuel_correct). A car gets about 0.035 s/lap faster as it burns fuel, which hides tyre wear. The model adds it back: corrected = lap_time + 0.035 × (lap_number − 1).
- Regression (fit_degradation). It runs np.polyfit of corrected lap time on tyre age for each (driver, stint) and keeps the slope, intercept and R². Stints with fewer than 5 clean laps are skipped.
- Summaries. compound_summary, team_comparison and season_vs_rivals take the median of the fits. The median resists outlier stints better than the mean does.

### Data Loading
Fits are computed during the ETL and stored in the degradation_fits table, so the API reads
precomputed results instead of refitting on every request:
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10

### Implementation
- `analysis/degradation.py`: cleaning, fuel correction, regression, summaries (pure pandas/NumPy)
- `src/storage.py`: get_degradation_laps, get_degradation_fits, get_season_degradation_fits
- `src/routes/degradation.py`: FastAPI router with caching and 404 handling
- `etl/load_openf1.py`: computes and saves fits for each race
- `frontend/pages/tire_degradation.py`: Streamlit page (Plotly charts)
- `tests/test_degradation.py`: Testing

### API Endpoints
GET	/degradation/{event_id}/fits	every stint fit for one race
GET	/degradation/{event_id}/summary?team=ferrari	compound medians + team comparison
GET	/degradation/{event_id}/laps?driver_id=...	one driver's clean, fuel-corrected laps
GET	/degradation/season/{season}?team=ferrari	the team's gap to the field at each race

If a race has no fits, the API returns 404 with a message to re-run the ETL.
Responses are cached for 10 minutes under keys that include the event ID, team and driver.

### Testing
python -m pytest tests/test_degradation.py -v

### Limitations
- No safety car data: OpenF1 does not provide track status, so safety car laps are caught only by the 7% slow-lap filter.
- Fixed fuel effect: 0.035 s/lap is a typical estimate. The real value varies by circuit and car.
- Linear model: real degradation can speed up late in a stint (the "cliff"). A straight line averages over that.
- Sample size: some compounds have only a few stints at some races. For example, Medium was not raced at Bahrain, and Soft was barely used in Canada. Medians from few fits are less reliable.
- Confounding factors: driving style, track evolution and car setup also affect the slope, so a rate is not purely a measure of tyre wear.
- Scope: only the first 10 races of 2024.



## Ferrari circuit telemetry — Zihao Guo

Compare Ferrari drivers' speed and braking around a circuit for the selected
race. The page shows each driver's peak recorded speed, a color-coded circuit
map, and speed and brake activation against estimated lap distance. Users can
choose the race, drivers, and metric or imperial units.

The feature uses `frontend/pages/circuit_telemetry.py` for the interface,
`src/routes/telemetry.py` for the API, and `analysis/telemetry.py` to prepare
the traces. The race telemetry implementation was merged in
[PR #20](https://github.com/heatherlarange/ds3500-final-project/pull/20).

The OpenF1 loader fetches race data and Ferrari race telemetry by default.
It selects the fastest recorded race lap for each Ferrari driver, matches speed
and brake readings to position by timestamp, and estimates distance along the lap.
Race sessions already in the database are kept. Use `--race-only` to skip
telemetry or `--race-telemetry-only` to backfill existing races.

Run these from the repository root with the project environment active:

```bash
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10
python -m uvicorn main:app --reload
```

If the race weekends are already loaded, add their race telemetry with:

```bash
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10 --race-telemetry-only
```

You can also import a CSV for one previously loaded round using
`--telemetry-csv /path/to/qualifying.csv`. The CSV needs one timed lap per
Ferrari driver, with columns
`driver,lap_number,lap_time_s,distance_m,speed_kmh,brake,x,y` and a brake flag
of 0 or 1.

In a second terminal, run `python -m streamlit run frontend/app.py` and open
**Circuit Speed and Braking**. The first command is needed once per race
weekend. The CSV import is local to `data/f1.db` and replaces only the supplied
drivers' qualifying traces for that event. Restart the servers if you import
telemetry after opening the page, since the API and frontend cache responses.

### Tests and limitations

Run `python -m pytest tests/test_telemetry.py -v` to check trace cleaning,
peak-speed calculation, distance ordering, and handling of insufficient data.
The visualizations compare each driver's fastest recorded race lap, not every
lap. Position and car data are matched by timestamp, lap distance is estimated,
and small differences in braking positions are approximate. The project demo
uses 2024 rounds 1–10; results describe those recorded sessions and conditions.


## Pit-Stop Strategy Analysis — Liam Steele

This feature allows users to compare tire strategies and
pit-stop performance between two drivers in a selected race.

### Features
- Interactive tire stint timeline
- Tire compound and stint length comparisons
- Individual pit-stop duration comparisons
- Total and average pit-lane time
- Average lap times across tire stints
- Handling of missing durations and zero-stop drivers

### Data Loading

Race data is collected using OpenF1 and Jolpica and stored
in the existing SQLite database.

Both loaders restrict 2024 imports to rounds 1–10. Existing local data
outside that range remains until removed separately.

```bash
python -m etl.load_openf1 --season 2024 --round 1
```

### Implementation
- `analysis/strategy.py`: Strategy calculations
- `src/routes/strategy.py`: API endpoint and caching
- `frontend/pages/pit_strategy.py`: Interactive visualizations
- `etl/load_openf1.py`: Alternative data loader
- `tests/test_strategy.py`: Automated tests

### API Endpoint

GET /strategy/{event_id}?driver_1=leclerc&driver_2=sainz

Responses are cached for 10 minutes using the event ID
and both driver IDs.

### Testing

```bash
python -m pytest tests/test_strategy.py -v
```

All 7 strategy tests passed.
All 20 project tests passed.

### Limitations

Pit-stop durations represent total pit-lane time rather
than stationary tire-changing time. Missing durations
are excluded from timing calculations. Safety car laps
may remain when track-status data is unavailable.
OpenF1 data loading is subject to API rate limits.
