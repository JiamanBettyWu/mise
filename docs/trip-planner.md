# Trip planner

[trip_planner.py](../backend/services/trip_planner.py) compiles a LangGraph
`StateGraph` once at import time and shares it across requests. Each request
has its own `PackingState`. Nodes return partial updates such as
`{"weather": ...}`, which LangGraph merges into that state.

```text
START ─┬─ get_weather → infer_weather_if_needed ─┐
       └─ get_catalog ──────────────────────────┴─ reason_and_select
                                                        ↓
                                                 generate_output
                                                        ↓
                                          check_gaps ── no gaps → END
                                               ↓ gaps
                                      plan_purchase_queries
                                               ↓ Send per gap
                                         search_one_gap
                                               ↓
                                      collect_purchases → END
```

## Wait for weather and catalog

OpenWeatherMap's `/forecast` covers five days. Full coverage passes through
unchanged. For partial or missing coverage, `infer_weather_if_needed` calls
Claude for a trip-level climate estimate and preserves coverage metadata.
Use dates within the forecast window to exercise live forecasts and dates
spanning or beyond the window to test the fallback.

The catalog branch finishes one step earlier. Keep the list-form join
`add_edge(["infer_weather_if_needed", "get_catalog"], "reason_and_select")`.
Separate edges let the catalog trigger selection before the weather branch
finishes (#2).

## Show the packing list before shopping

Sonnet selects items in `reason_and_select`. The pure Python
`generate_output` groups `candidate_items` immediately so the web UI can
display the packing list while shopping results are pending (#124).
`POST /trips/plan/stream` sends node progress over server-sent events.
`POST /trips/plan` waits for the final JSON response.

The conditional router `check_gaps` returns a label without changing state.
A complete wardrobe ends the run here. Otherwise one Haiku call plans Google
Shopping queries for all gaps using `profile.shopping_department` and
applicable preferences. On failure, each query defaults to the department
followed by the gap item.

## Keep search failures local

`dispatch_gap_searches` creates one LangGraph `Send` per gap. Each
`search_one_gap` runs in the same graph step with its own Weave trace.
Concurrency scales with gap count, which is usually small. The former
thread pool capped it at eight (#107, #111).

Each worker returns a list containing a `(gap_index, suggestion)` pair.
The `operator.add` reducer concatenates these lists and `collect_purchases`
sorts by index to restore the original order. Failed or empty searches
keep the gap visible with `results=[]`. Set `SKIP_PURCHASE_SEARCH=1` to
exercise that path locally without spending SerpAPI quota.
