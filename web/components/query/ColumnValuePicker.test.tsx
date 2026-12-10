// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ColumnValuePicker } from "./ColumnValuePicker";

/** R14b — a column of a person's identifiers: the table lists none of its values, and the picker says why rather than
 *  reading as "could not be read" or as an empty column. */
describe("the value picker over a person's identifiers", () => {
  it("says the values are withheld, in the table's own sentence", async () => {
    const said = "Identifiers masked: email (an email address) — 2 value(s).";
    render(
      <ColumnValuePicker
        column="email"
        rows={[["[REDACTED]"], ["[REDACTED]"]]}
        columnIndex={0}
        truncated
        fetchDistinct={async () => ({ values: [], truncated: false, source: "thelook.users", withheld: said })}
        onApply={() => {}}
        onClose={() => {}}
      />,
    );
    await waitFor(() => expect(screen.getByText(/lists none of this column's values/)).toBeTruthy());
    expect(screen.getByText(new RegExp(said.replace(/[().]/g, "\\$&")))).toBeTruthy();
    expect(screen.queryByText(/could not be read live/)).toBeNull();
  });
});
