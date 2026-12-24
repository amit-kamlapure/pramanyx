# Profiles

Open **Settings → Profiles**. The Manage tab requires `admin.manage_profiles`. The **Profile administrator** role pairs this permission with viewer access. Use **My pins** to manage pinned Home resources when your profile allows it.

## Roll out a team layout

1. Duplicate a starter or create a profile. A description can seed a draft using local rules. Check the generated tools and topics.
2. Choose the tools available to the team and select the start page. The sidebar always follows the same product order and labels. Home, Inbox and the first page always stay visible. Settings remains available for recovery.
3. Choose Home widgets, pins, onboarding, focus metrics and a perspective. Pinned assets must also be available to the reader. Recommended subscriptions are opt-in. A perspective guides answer presentation and leaves the governed metric definition unchanged.
4. Review the navigation preview and try both a visible and an excluded shortcut. Assign individuals, groups or a default. Save a draft to leave the current version in place.
5. Review the differences before publishing. The known audience count comes from local rosters and explicit assignments. It cannot count every future or externally managed member.
6. Use **History** to restore a published layout and its assignments as a new version. Review the audience again. Publishing invalidates previous personal changes. A stale editor must reload before saving.

**Home pins** can be managed by administrators or editable by members. Earlier Flexible and Personal profiles both allow pin edits. Older personal labels, hidden items, profile selections and section orders are ignored. Imports and rollbacks use the standard sidebar arrangement.

Export, import and duplicate omit assignments. Files can still contain internal asset names, identifiers and onboarding text. Review them before sharing. Visit counts are aggregate workspace visits.

## Resolution and visibility

One profile applies automatically. Direct assignments take precedence over group assignments, then workspace and organization defaults. Priority, workspace specificity and stable profile ID break ties within a tier. Without assignments, organization administrators use All tools, writers use Analyst and readers use Business. Retiring a default can restore the starters.

The server resolves the organization and actor from the session. Profiles are scoped by organization and personal settings by workspace, actor and profile. To map identity groups, set `PRAMANYX_OIDC_PROFILE_GROUPS_CLAIM` to a verified claim containing a list of local group IDs. This mapping selects profiles only. Missing or malformed configured claims fail sign-in. Test the claim in a separate tenant first.

The sidebar, global search, command aliases, profile-aware standalone pages and Discover use the effective tool set. The shell waits for resolution and refreshes on focus, same-browser change notifications and every 30 seconds while visible. Existing resource permissions still apply. **Use roles and resource grants for data access restrictions.** A navigation profile alone does not revoke API access, shared embeds or previously delivered data.

## Release checks in the UI

- Save a draft in one tab. Confirm the published layout stays active in another. Publish, then check the sidebar, direct links, search by standard labels, keyboard selection and browser Back.
- Verify the same order after a reload and after collapsing the sidebar. Edit and reset Home pins. Check that managed pins remain locked.
- Switch between pins on different connections. Verify the title, connection, conversation, governed answer and source all match.
- Change a group assignment. Verify that only assigned tools appear in the fixed order for each member and that old selections cannot restore access.
