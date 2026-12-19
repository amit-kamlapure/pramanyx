// @vitest-environment jsdom
/** The welcome (audit R9): the whole page on an install that has asked nothing; offered to a newcomer on a populated one
 *  too, and dismissible there — the dismissal kept in this browser. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { WELCOME_DISMISSED_KEY, Welcome } from "@/components/home/Welcome";
import { fireEvent, screen } from "@/lib/testing";
import { render } from "@/lib/testingProfile";

const doors = { onAddConnection: vi.fn(), onTryDemo: vi.fn(), demoLoading: false, onAsk: vi.fn() };
afterEach(() => localStorage.clear());

describe("the welcome", () => {
  it("is offered on a populated install, without repeating Ask, and Dismiss keeps it closed", async () => {
    const { unmount } = render(<Welcome firstRun={false} {...doors} />);
    expect(await screen.findByText("New here?")).toBeInTheDocument();
    expect(screen.queryByText("Ask now")).toBeNull();
    fireEvent.click(screen.getByText("Load the demo"));
    expect(doors.onTryDemo).toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("home-welcome-dismiss"));
    expect(screen.queryByTestId("home-welcome")).toBeNull();
    expect(localStorage.getItem(WELCOME_DISMISSED_KEY)).toBe("1");
    unmount();
    render(<Welcome firstRun={false} {...doors} />);
    await new Promise(r => setTimeout(r, 0));
    expect(screen.queryByTestId("home-welcome")).toBeNull();
  });

  it("is the page on a first run, and cannot be dismissed there", async () => {
    localStorage.setItem(WELCOME_DISMISSED_KEY, "1");
    render(<Welcome firstRun {...doors} />);
    expect(await screen.findByText("Welcome to Pramanyx")).toBeInTheDocument();
    expect(screen.queryByTestId("home-welcome-dismiss")).toBeNull();
  });
});
