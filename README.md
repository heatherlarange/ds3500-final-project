# ds3500-final-project

f1-analysis/
├── app.py                    # home page (shared, edit rarely)
├── pages/
│   ├── race_pace.py        # Person A
│   ├── pit_strategy.py     # Person B
│   ├── tire_degradation.py # Person C
│   └── circuit_telemetry.py# Person D
├── src/
│   ├── db.py                 # shared: connection + common queries
│   ├── charts.py             # shared: team colors, compound colors, chart styling
│   ├── config.py             # shared: seasons, DB path, constants
│   └── features/
│       ├── 1_race_pace.py      # Person A's logic
│       ├── 2_strategy.py       # Person B's logic
│       ├── 3_degradation.py    # Person C's model
│       └── 4_telemetry.py      # Person D's logic
├── etl/
│   ├── schema.sql            # table definitions (agree on this first)
│   └── load_data.py          # pulls from API → SQLite
├── tests/
├── data/                     # gitignored
├── .gitignore
├── requirements.txt
└── README.md