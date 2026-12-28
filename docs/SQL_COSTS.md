# SQL costs and reservations

## Configure and inspect

In Spend, choose **SQL costs** and **Edit SQL price card**. The plan applies to this organization. Managing it requires the organization management permission used for usage caps. Spend and recording a normalized weekly bill require billing permission. Leave a rate blank when it is unknown. Use zero only when the service is included. The source label and USD rates appear to analysts, so use a safe label and planning rates suitable for them. Previous runs retain their card revision.

The SQL Editor **Estimate** button shows a per-statement range and checks the remaining budget. **Run at reviewed rates** passes that revision through to each statement. An administrator changing the rates invalidates that review. Keyboard runs, builder runs, counts and subsequent page requests use the current policy at dispatch. Other product surfaces and provider-native controls have separate policies. The pre-existing model and outbound usage caps are independent.

Compare the cost ID on the receipt, in Query History details and under **SQL costs**. History needs current access to the original statement. A cached result can have a receipt without a fresh warehouse history row. Spend shows the signed reader’s last 25 cost records without SQL or private statement identifiers. A receipt’s cost is a separate lookup so later bills cannot change signed content.

## Arithmetic and limits

The estimates use the platform charge once, one SQL dispatch per attempt and a configurable expected result size. The low estimate excludes transfer. The high estimate prices the expected bytes, including any allowance. It is a forecast, never a provider spending ceiling. The local measurement counts compact UTF-8 JSON bytes of the returned rows before transport. Provider scan volume, headers, compression and internal warehouse work are outside that measurement. A cache hit skips SQL dispatch but can have a platform and transfer charge. The pricing library also handles supplied token and idle measurements. It does not infer any model or idle consumption from SQL duration.

USD inputs accept six decimal places for rates and two for daily limits. The model totals unrounded decimal components and rounds once per logical run to cents, with halves rounded up. A completed run replaces its hold with that measured amount. Every pending hold and every completion since UTC midnight counts against admission. Open holds carry across midnight. An overrun stays visible and reduces available funds for the next request. Admission does not change result, time or movement limits.

Advisory budgets allow work with warnings. Enforced budgets hold an unknown forecast and refuse reservations that would exceed either the organization pool or the per-person share. The retry of a refused DuckDB date function needs a new reservation check before its extra dispatch. Connector-internal retries invisible to the application are outside this calculation. A stopped request before dispatch releases its reservation. Once a statement reaches the execution path, a cancelled attempt can still incur cost.

The governance store serializes reservation, rate changes and settlement per organization. A repeated settlement with the same ticket and identical evidence returns the existing result. A conflicting settlement fails. Lost evidence leaves a pending reservation, with no speculative release and no automatic SQL replay. Recover using the original ticket, actor and verified attempt data through the settlement function. Do not release a hold based on age alone. A new client submission represents a new logical run.

## Weekly bill

**Compare weekly bill** remains read-only. Use a redacted file with stable line IDs unique across the organization, for example provider/invoice/line. Compare the seven UTC days containing the charged activity. **Record balanced bill** saves the comparison explicitly. A duplicate upload cannot double charge, and any overlap with a different bill rejects the entire import. Store only digests of normalized bill and line identity, amounts, dates, author and linked local run IDs. Only warehouse lines matched by local run ID appear on that run. Trace matches are weekly attribution only. Unmatched costs stay unallocated. A recorded invoice never debits the budget again.

## Private verification

Use the [retail benchmark setup](RETAIL_BENCHMARK.md) with the pinned reference and a fresh scratch checkout. Use only the isolated loopback services. Run these commands sequentially before stopping the web process.

```sh
"$py" -Bu scripts/verify_sql_budget.py "$LAB/priced" "$REF"
"$py" -Bu scripts/verify_weekly_spend.py "$LAB/weekly"
"$py" -B -m pytest -v -rs --tb=short tests/unit/test_sql_budget.py
```

The signed UI trial uses the finance account, a second reader, invented prices and a manual bill import. PostgreSQL socket restart requires PRAMANYX_PG_SOCKET_BIN. A skip leaves restart coverage open. Real charges, negotiated rates and provider enforcement require separate authorization and testing.
