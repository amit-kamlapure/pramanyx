import { describe, expect, it } from "vitest";

import { engineName } from "./engineName";

describe("engineName", () => {
  it("names a warehouse by its declaration", () => {
    expect(engineName({ conn_type: "bigquery", dialect: "bigquery" })).toBe("BigQuery");
  });
  it("names an upload by the engine its SQL runs on, never the card's action", () => {
    expect(engineName({ conn_type: "local_upload", dialect: "duckdb" })).toBe("DuckDB");
    expect(engineName({ conn_type: "local_upload" })).toBe("DuckDB");
  });
  it("names a connection with no declaration by its dialect's engine", () => {
    expect(engineName({ conn_type: "sheets", dialect: "duckdb" })).toBe("DuckDB");
    expect(engineName({ conn_type: "pramanyx_ops", dialect: "duckdb" })).toBe("DuckDB");
  });
});
