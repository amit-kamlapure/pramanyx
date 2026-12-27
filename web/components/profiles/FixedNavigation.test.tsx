import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { render } from "@/lib/testingProfile";
import { fixedNavigation, makeProfile } from "@/lib/profiles";
import { proposeProfile } from "@/lib/profileIntelligence";
import ProfileEditor from "./ProfileEditor";

describe("Fixed sidebar", () => {
  it("uses the same groups and order for old layouts and generated assignments", () => {
    const old = { ...makeProfile(), labels: { dashboards: "Custom" }, hidden: ["builder"],
      sections: [{ label: "Mine", items: ["builder", "inbox", "dashboards", "home", "builder"] }] };
    const fixed = fixedNavigation(old);
    expect(fixed).toMatchObject({ labels: {}, hidden: [], sections: [
      { label: "", items: ["home", "inbox"] },
      { label: "Data & SQL", items: ["builder"] },
      { label: "Analytics", items: ["dashboards"] },
    ] });
    const draft = proposeProfile("Start on SQL Editor then Apps", makeProfile());
    expect(draft.landing).toBe("builder");
    expect(draft.sections).toEqual(fixed.sections);
  });

  it("allows administrators to assign tools without specifying their position", () => {
    const change = vi.fn();
    const profile = makeProfile();
    const { container } = render(<ProfileEditor value={profile} workspace="w1" groups={[]} usage={{}} onChange={change} />);
    expect(container.querySelector('[draggable="true"]')).toBeNull();
    expect(screen.queryByRole("tab", { name: "Navigation" })).toBeNull();
    expect(screen.getByRole("checkbox", { name: "Home" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Apps" }));
    expect(change).toHaveBeenCalledWith(expect.objectContaining({ sections: [
      ...profile.sections, { label: "Analytics", items: ["dashboards"] },
    ] }));
  });

  it("keeps personal editing limited to pins", () => {
    render(<ProfileEditor personal value={makeProfile()} workspace="w1" groups={[]} usage={{}} onChange={vi.fn()} />);
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: /Hide|Rename|Add section/ })).toBeNull();
  });
});
