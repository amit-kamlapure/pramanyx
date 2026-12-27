// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AccountMenu } from "./AccountMenu";

vi.mock("@/lib/profiles", () => ({ useExperience: () => ({
  workspace: "north", actor: "Jordan", allows: () => true,
}) }));
const props = {
  choices: [{id: "a", name: "Sales"}, {id: "b", name: "Inventory"}], conn: "a",
  spaces: [{id: "north", name: "North region"}], onSettings: vi.fn(), onConnection: vi.fn(),
};

describe("Coworker sidebar account", () => {
  it("shows the active scope and switches connections from the footer", async () => {
    const user = userEvent.setup();
    render(<AccountMenu expanded {...props} />);
    await user.click(screen.getByRole("button", { name: /Jordan, North region · Sales/ }));
    expect(screen.getByRole("combobox", {name: "Workspace"})).toBeDisabled();
    expect(screen.queryByText("Sign out")).toBeNull();
    await user.click(screen.getByRole("combobox", {name: "Connection"}));
    await user.click(await screen.findByRole("option", {name: "Inventory"}));
    expect(props.onConnection).toHaveBeenCalledWith("b");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps settings accessible from a collapsed sidebar", async () => {
    const user = userEvent.setup();
    render(<AccountMenu expanded={false} {...props} />);
    await user.click(screen.getByRole("button", {name: /Account and workspace/}));
    await user.click(screen.getByRole("button", {name: "Customizations"}));
    expect(props.onSettings).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
