"""Run in the integrator's private sync Playwright fixture. No startup, login or API writes here.

Use two tabs in the same disposable workspace. The first has a published
custom app linked to the stable sheet open in View. The second is on the
Spreadsheets list. Only the single-use trial sheet is removed.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit


def exercise(
    owner, sheets, *, run_id: str, title: str, published: int, check_reader=None
) -> None:
    from playwright.sync_api import expect

    source, other = urlsplit(owner.url), urlsplit(sheets.url)
    if (
        source.hostname not in {"127.0.0.1", "localhost", "::1"}
        or source.port in {3000, 3001, 8000, 18381}
        or (source.scheme, source.netloc) != (other.scheme, other.netloc)
        or not re.fullmatch(r"[a-z0-9]{8,16}", run_id)
    ):
        raise ValueError(
            "Use a disposable local build and an eight to sixteen character test run ID."
        )
    stable, trial = f"41 stable {run_id}", f"41 trial {run_id}"
    records = owner.get_by_role("region", name="Linked records")
    expect(records).to_contain_text(stable)
    owner.get_by_test_id("custom-app-edit-open").click()
    owner.get_by_role("combobox", name="Source sheet").click()
    owner.get_by_role("option", name=trial, exact=True).click()
    owner.get_by_test_id("custom-app-edit-keep-button").click()
    expect(owner.get_by_test_id("custom-app-edit-keep-button")).to_have_count(
        0, timeout=120_000
    )
    owner.get_by_test_id("custom-app-inspect-open").click()
    review = owner.get_by_role("region", name="Release check")
    expect(review).to_contain_text(f"Saved version {published + 1} · draft")
    expect(review).to_contain_text(f"Readers see version {published}.")
    expect(review).to_contain_text("Changed sheet")
    expect(review).to_contain_text(trial)
    expect(review).to_contain_text(stable)

    sheets.bring_to_front()
    sheets.get_by_role("button", name=f"Remove {trial}", exact=True).click()
    warning = sheets.get_by_role("group", name=f"Remove {trial}", exact=True)
    expect(warning.get_by_role("listitem")).to_have_count(1)
    expect(warning.get_by_role("listitem")).to_contain_text(
        f"Your App “{title}” (draft)"
    )
    expect(warning).to_contain_text("It was made blank here")
    sheets.get_by_role("group", name=f"Remove {trial}", exact=True).get_by_role(
        "button", name="Remove the sheet", exact=True
    ).click()
    expect(sheets.get_by_text(f"{trial} was removed.", exact=True)).to_be_visible()

    owner.bring_to_front()
    review.get_by_role("button", name="Check again").click()
    expect(review).to_contain_text("Linked sheet unavailable")
    expect(review.get_by_text(f"{title} · draft", exact=True)).to_be_visible()
    if check_reader:
        owner.get_by_test_id("dashboard-publish-view").locator(
            "visible=true"
        ).first.click()
        with owner.expect_response(
            lambda response: (
                "/publish?" in response.url and response.request.method == "POST"
            )
        ) as attempted:
            owner.get_by_test_id("dashboard-publish-go").click()
        assert attempted.value.status == 422, attempted.value.status
        expect(owner.get_by_test_id("dashboard-write-refusal")).to_contain_text(
            "Linked sheet unavailable"
        )
        owner.get_by_test_id("dashboard-publish").get_by_role(
            "button", name="Close", exact=True
        ).click()
        check_reader("blocked")
    owner.get_by_test_id("custom-app-retest").click()
    expect(owner.get_by_test_id("custom-app-test")).to_contain_text(
        "Last test · did not pass"
    )
    expect(review).to_contain_text(f"Saved version {published + 2} · draft")
    expect(review).to_contain_text(f"Readers see version {published}.")
    if check_reader:
        check_reader("failed")
    review.get_by_role("button", name=f"Restore version {published} as draft").click()
    expect(review).to_contain_text(f"Saved version {published + 3} · draft")
    expect(review).to_contain_text(f"Readers see version {published}.")
    expect(records).to_contain_text(stable)
    expect(review).not_to_contain_text("Linked sheet unavailable")
