# ds3500-final-project

ds3500-final-project/
│
├── main.py                     # FastAPI app: shared endpoints (/health, /seasons, /events/...) + includes each feature's router
├── requirements.txt            # all Python packages: FastF1, pandas, FastAPI, Streamlit, Plotly, pytest, ...
├── README.md                   # how to set up, run the ETL, start the API and the app
├── .gitignore                  # keeps data/, *.db, caches and venvs out of git
│
├── etl/                        # EXTRACT + LOAD: FastF1 → cleaned tables → SQLite (run once, offline)
│   ├── schema.sql              #   every table definition; the contract all SQL depends on
│   └── load_data.py            #   CLI: python -m etl.load_data --season 2024 --round 1
│
├── config/                     # settings, not code
│   └── pipeline.yaml           #   MP1-style cleaning rules, one section per table (laps, results, qualifying)
│
├── data_pipeline/              # MP1: reusable validate → clean → report pipeline
│   ├── data_loaders.py         #   load CSV / JSON / YAML                          (MP1, unchanged)
│   ├── data_validator.py       #   required columns + numeric checks               (MP1, unchanged)
│   ├── data_processor.py       #   duplicates, missing values, outliers, report    (MP1, unchanged)
│   ├── data_output.py          #   save a DataFrame to CSV                         (MP1, unchanged)
│   ├── utils.py                #   logging setup, input file checks                (MP1, unchanged)
│   └── f1_cleaning.py          #   F1 additions: primary keys, compound names, impossible lap times
│
├── src/                        # MP2 + MP3: API backend (database, caching, request handling)
│   ├── database.py             #   SQLite connection (foreign keys on) + runs schema.sql
│   ├── storage.py              #   F1Storage: ALL SQL lives here (ETL writes + API reads)
│   ├── cache.py                #   F1Cache: FakeRedis response cache, 10-minute expiry
│   ├── deps.py                 #   the one shared storage + cache used by main.py and routers
│   ├── models.py               #   Pydantic request/response models (incl. MP2's ProcessConfig)
│   ├── middleware.py           #   logs every request with an ID + timing                (MP3, unchanged)
│   ├── utils.py                #   logging setup + df_to_records (NaN → None for JSON)
│   └── routes/                 #   one FastAPI router per feature: request → cache → storage → analysis → JSON
│       ├── race_pace.py        #     Feature 1: /race-pace/...                ✅ done
│       ├── strategy.py         #     Feature 2: tire stints and pit-stop comparisons ✅ done
│       ├── degradation.py      #     Feature 3: degradation rates per compound
│       └── telemetry.py        #     Feature 4: speed traces, braking zones
│
├── analysis/                   # pure pandas / modeling logic: no SQL, no FastAPI, no Streamlit
│   ├── race_pace.py            #   clean laps, head-to-head, pace gap, season trend     ✅ done
│   ├── strategy.py             #   build stints, detect pit stops, summarize strategies ✅ done
│   ├── degradation.py          #   fuel correction + regression of lap time vs tyre age
│   └── telemetry.py            #   downsample telemetry, speed/braking comparisons
│
├── frontend/                   # Streamlit app: only draws charts, gets all data from the API
│   ├── app.py                  #   home page (run: streamlit run frontend/app.py)       (empty)
│   ├── api.py                  #   fetch(): shared API helper with readable errors
│   ├── charts.py               #   shared team colors, compound colors, chart styling
│   └── pages/                  #   one page per feature (Streamlit builds the sidebar from this folder)
│       ├── race_pace.py        #     Feature 1                                         ✅ done
│       ├── pit_strategy.py     #     Feature 2: strategy comparisons                       ✅ done
│       ├── tire_degradation.py #     Feature 3
│       └── circuit_telemetry.py#     Feature 4
│
├── fixtures/                   # small sample data for tests (no FastF1 download needed)
│   └── sample_laps.csv
│
├── tests/                      # pytest, MP3 style: TestClient + temporary database
│   ├── conftest.py             #   ✚ fixtures: temp F1Storage, fresh cache, API client
│   ├── test_pipeline.py        #   ✚ clean_table / f1_cleaning
│   ├── test_analysis.py        #   ✚ analysis functions on fixture laps
│   └── test_api.py             #   ✚ endpoints, caching, error codes
│
├── data/                       # gitignored, built locally by the ETL
│   ├── f1.db                   #   the SQLite database
│   └── fastf1_cache/           #   FastF1's downloads, so each race is downloaded once
│
└── team/                       # one planning note per team member

FastF1 ─► etl/ ─► data_pipeline/ (MP1 clean + report) ─► data/f1.db
                                                            │
frontend/pages ─► frontend/api.py ─HTTP─► main.py / src/routes ─► src/cache ─► src/storage (SQL)
                                                     └─► analysis/ (calculations)

# To Run (in progress)
python -m pip install -r requirements.txt     # or in a virtual environment
python -m etl.load_data --season 2024 --round 1
python -m uvicorn main:app --reload           # terminal 1
streamlit run frontend/app.py                 # terminal 2

## Ferrari circuit telemetry demo

The OpenF1 loader fetches race data and Ferrari qualifying telemetry by default.
It selects the fastest timed lap reported for each Ferrari driver, matches speed
and brake readings to position by timestamp, and estimates distance along the lap.
Qualifying sessions already in the database are kept. Use `--race-only` to skip
qualifying telemetry or `--qualifying-telemetry-only` to backfill existing races.

Run these from the repository root with the project environment active:

```bash
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10
python -m uvicorn main:app --reload
```

If the race weekends are already loaded, add their qualifying traces with:

```bash
python -m etl.load_openf1 --season 2024 --round 1 2 3 4 5 6 7 8 9 10 --qualifying-telemetry-only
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
