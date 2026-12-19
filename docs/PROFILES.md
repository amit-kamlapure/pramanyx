# Profiles

Open **Settings → Profiles**. The Manage tab requires `admin.manage_profiles`. The **Profile administrator** role pairs this permission with viewer access. Use **My shortcuts** to customize your current assignment.

## Roll out a team layout

1. Duplicate a starter or create a profile. A description can seed a draft using local rules. Check the generated tools and topics.
2. Arrange sections, rename tools, select the first page and mark required shortcuts. Home, Inbox and the first page always stay visible. Settings remains available for recovery.
3. Choose Home widgets, pins, onboarding, focus metrics and a perspective. Pinned assets must also be available to the reader. Recommended subscriptions are opt-in. A perspective guides answer presentation and leaves the governed metric definition unchanged.
4. Review the navigation preview and try both a visible and an excluded shortcut. Assign individuals, groups or a default. Save a draft to leave the current version in place.
5. Review the differences before publishing. The known audience count comes from local rosters and explicit assignments. It cannot count every future or externally managed member.
6. Use **History** to restore a published layout and its assignments as a new version. Review the audience again. Publishing invalidates previous personal changes. A stale editor must reload before saving.

| Mode | Personal changes |
| --- | --- |
| Locked | None |
| Flexible | Reorder within assigned sections, hide optional tools and edit pins |
| Personal | Flexible controls plus section changes and labels |

Export, import and duplicate omit assignments. Files can still contain internal asset names, identifiers and onboarding text. Review them before sharing. Usage suggestions use aggregate page visits within the selected workspace. A visit count does not measure unique people.

## Resolution and visibility

Direct assignments take precedence over group assignments. Only profiles tied for the highest priority and workspace specificity within the winning tier are selectable. A stable ID breaks any remaining tie for initial selection. A saved selection must still be eligible. With no explicit assignments, one workspace default wins, followed by the organization default and role-based starters. Set distinct priorities if defaults overlap. Retiring a default can restore the starters. Configure a narrow organization default before retiring a more specific one.

The server resolves the organization and actor from the session. Profiles are scoped by organization and personal settings by workspace, actor and profile. To map identity groups, set `PRAMANYX_OIDC_PROFILE_GROUPS_CLAIM` to a verified claim containing a list of local group IDs. This mapping selects profiles only. Missing or malformed configured claims fail sign-in. Test the claim in a separate tenant first.

The sidebar, global search, command aliases, profile-aware standalone pages and Discover use the effective tool set. The shell waits for resolution and refreshes on focus, same-browser change notifications and every 30 seconds while visible. Existing resource permissions still apply. **Use roles and resource grants for data access restrictions.** A navigation profile alone does not revoke API access, shared embeds or previously delivered data.

## Release checks in the UI

- Save a draft in one tab. Confirm the published layout stays active in another. Publish, then check the sidebar, direct links, search by old and new labels, keyboard selection and browser Back.
- Hide an optional shortcut, verify its pins disappear, then reset. Verify required tools cannot be hidden and locked profiles cannot be customized.
- Switch between pins on different connections. Verify the title, connection, conversation, governed answer and source all match.
- Change a group assignment and check the profile picker with an actual member and nonmember. Repeat across organizations and check that an old selection cannot restore access. Test with your deployed identity provider before rollout.
