# Move a saved SQL chart into Apps

Open **Saved queries → Open draft**. Use a query you own, select the original connection and schema, and run the whole statement. A query result should contain one row per plotted category or time period. For example, with an orders table containing region, category and amount, enter North for the region and run this query.

```sql
SELECT category, SUM(amount) AS revenue
FROM orders
WHERE region = :region
GROUP BY category
ORDER BY revenue DESC
```

1. Choose **Chart** in the result tabs. Check the category and measure in the visualization editor. The dashboard uses the last run. Rerun the SQL if you changed a field afterward.
2. Choose **Create dashboard** and then **Open private dashboard**. A new private draft appears in Apps. Keep your SQL tab open for comparison.
3. Compare the category totals with the grid. Change **Region**, reload and check the selection. Use **Reset** to return to the author's default. The chart reads live data, so compare with the same source, time range and permissions.
4. Before **Publish**, review the values and the audience. A reader can change these controls. Use data access rules for any restriction that must hold for all queries. Avoid putting sensitive values in defaults, labels or SQL. Publish only to an approved audience.
5. A published copy keeps the SQL used to produce it. The author's SQL details link to the current saved query. Editing the original later does not rewrite a publication. For a revision, update the draft, compare the totals and choose **Publish your changes**. Changing the card's statement detaches its original reference. Start from the updated saved query to get a fresh reference.

## Converting common query patterns

| Existing filter | In SQL Editor | In the dashboard |
|---|---|---|
| Fixed region | `WHERE region = 'North'` | Stays fixed in the SQL |
| Reader-selected region | `WHERE region = :region` | `WHERE region = {{region}}` |
| Date range | `WHERE sold_at >= :start_day AND sold_at < :end_day` | Set both widgets to Date. The end is exclusive. A relative date becomes the specific day the query used. |
| Minimum amount | `WHERE amount >= :minimum` | Use a number widget. Zero remains a number. |
| Multiple countries | `WHERE country IN :countries` | Use a multiselect. The dashboard adds parentheses around `{{countries}}`. |

Use up to eight parameter names. Begin with a lowercase letter, followed by lowercase letters, digits or underscores, up to 40 characters. Leave placeholders unquoted. The dashboard receives the values from the run. Saved dropdown choice lists and queries that supply choices do not move with them.

### Keep text codes and names intact

In SQL Editor, use `WHERE region IN :regions`. Configure **Regions** as a multiselect. For a list supplied by a saved query, use a single column such as `SELECT DISTINCT region FROM orders ORDER BY region`. Pick the entries and run the query before creating the chart.

In the dashboard, a comma separates entries. Double quotes keep a comma within a name and preserve a code that looks like a number. Enter `"001", "North, East", West` for three text entries. The code `"001"` stays distinct from `"1"`. A bare `1` is a number. After editing, leave the field to apply the change. Compare the result with SQL Editor, then use **Reset** to restore the published selection.

If **Create dashboard** is missing, save and rerun the entire statement on the same connection. Check for duplicate queries and avoid running a selection. For grid-only filters, move the condition into SQL. For cut results, aggregate first or use a deliberate SQL limit and rerun. For pivots, maps and display calculations, use a supported chart or move the calculation into SQL. **Pin to the dashboard** is the separate Briefing shortcut for unfiltered results.
