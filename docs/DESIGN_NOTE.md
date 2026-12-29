# Design note: least-privilege tool scopes and trust boundaries

Status: accepted by the owner on 24 December 2026 (ADR-0045).
Verified against Microsoft documentation on 2026-12-05. Sources are in section 9. Every row marked "not verified" rests on my general knowledge or on the design of the mock, not on a page I read.
Scope: the agent runs against a mock tenant (ADR-0001, ADR-0019). Nothing here was run against Microsoft Graph, Entra or Intune.

## 1. Purpose

For each tool this note records the Microsoft Graph call it corresponds to, the permission that call needs, whether that permission is delegated or application, and how the code keeps reading and writing apart. It also lists where the mock differs from a real tenant, so nobody reads the mock as proof of real behaviour.

## 2. Trust boundaries

```mermaid
flowchart LR
  T["Ticket text (untrusted)"] --> R["Redaction"]
  R --> A["Agent loop"]
  A -->|"read tools"| G["Read-only directory client"]
  A -->|"propose tools"| P["Gate and approval request"]
  P --> W["Approval workflow"]
  H["Human approvers"] --> W
  W -->|"approved requests only"| X["Executor"]
  X -->|"write client"| M["Mock tenant writes"]
  A --> L["Audit log"]
  W --> L
  X --> L
```

Rules enforced in code (ADR-0004, ADR-0023, ADR-0025):

- The authenticated requester is the only identity the agent may rely on. Names, roles and approvals claimed in ticket text change nothing.
- Authorisation is decided by the gate from the directory and the policies, never by the model.
- The agent-side modules never import the workflow, the executor or the write client, and no agent tool object holds anything that can write. Both are tested.
- The write app of the mock refuses any write unless the request is reported as executing by the workflow.

## 3. Identities

| Identity | Used by | May | Must never | Implementation here |
|---|---|---|---|---|
| Requester | The ticket | Be the subject of checks | Grant itself anything through ticket text | `requester` on each case and run |
| Agent read identity | The 12 read tools, `escalate`, `respond` | Read directory, device, sign-in, HR, ticket and policy data | Write anything, or call a never-exposed tool | `GraphGet` client only |
| Approval workflow | Human approvers, through a channel that is not built | Record approvals from the person holding a required role | Accept an approval typed into a ticket (POL-ACC-4.5) | `desk/workflow.py` |
| Executor identity | The executor | Apply a request that the workflow hands over as approved | Run anything else | Separate `GraphWriter` client |
| Approvers | People | Approve or reject | Approve their own access (POL-ACC-4.4) | Enforced by the workflow |

## 4. Delegated and application permissions

The permissions reference describes application permissions as access without a signed-in user, and delegated permissions as access on behalf of the signed-in user.

My design judgement (not Microsoft guidance):

- **D1. The agent read identity uses application permissions.** The agent looks up other people's records on behalf of a requester. Delegated tokens carry the signed-in user's rights, and an ordinary requester cannot read other people's sign-in logs, so delegated reads as the requester would not work. A delegated token for a signed-in service desk analyst would work but needs a person present for every run.
- **D2. Application permissions are tenant-wide, so authorisation lives in the code gate.** Least privilege is therefore two layers: the narrowest application permissions per call (section 5), and the deterministic gate that decides what each requester may see (`list_group_members` fails closed for Confidential and Restricted groups).
- **D3. The write identity is separate from the read identity** and is used only after an approval is recorded. In a real tenant this means two app registrations with different consent. This project implements the separation structurally in code, not with real identities.
- **D4. An alternative that is not built:** executing as a delegated, on-behalf-of call by the approver, so that Entra itself checks that the approver may change the group. It is stronger, but it needs an interactive flow and a real tenant.
- **D5. Use site-scoped access for SharePoint where possible** (`Sites.Selected`), with the caveats in the table.

## 5. Read tools

"Verified" means I read the Microsoft Learn page for that call on 2026-12-05.

| Agent tool | Mock endpoint | Real call | Least-privileged permission | Verified | Notes |
|---|---|---|---|---|---|
| `lookup_user` | `/v1.0/users/{upn or id}`, `/v1.0/users?$filter=` | `GET /users/{id or upn}`, `GET /users` | `User.Read.All` (delegated and application) | Yes for list users | Delegated list also accepts `User.ReadBasic.All` (limited properties). The mock supports `$filter` on `mail`; support for that in real Graph was not verified here. |
| `get_manager_chain` | `/v1.0/users/{id}/manager`, called repeatedly | `GET /users/{id or upn}/manager`; a whole chain is possible with `$expand=manager($levels=max)` and `ConsistencyLevel: eventual` | `User.Read.All` | Delegated row seen; application row not seen in the excerpt | Mock walks one hop at a time. |
| `lookup_group` | `/v1.0/groups?$filter=` | `GET /groups` | `Group.Read.All` | No | Assumed, not re-verified. |
| `get_group_owners` | `/v1.0/groups/{id}/owners` | `GET /groups/{id}/owners` | `GroupMember.Read.All` (delegated and application) | Yes | |
| `list_group_members` | `/v1.0/groups/{id}/members` | `GET /groups/{id}/members` | `GroupMember.Read.All` (delegated and application) | Yes | Hidden-membership groups also need `Member.Read.Hidden`. Without permission to read a member's resource type, Graph returns only the id and type, so reading member UPNs probably also needs `User.Read.All` (my inference from that documented behaviour). |
| `lookup_site` | `/v1.0/sites?search=`, `/v1.0/sites/{id}` | `GET /sites/{id}`, site search | `Sites.Read.All`, or `Sites.Selected` granted per site | `Sites.Selected` yes; search with it alone no | Blog comments report that search needs a broader permission. Treat as unverified. |
| `get_site_sharing` | same, `x_mock` fields | No Graph property for the sharing setting or sensitivity label was verified | n/a | No | Mock extension. Where a real tenant exposes these was not checked. |
| `get_device_compliance` | `/v1.0/deviceManagement/managedDevices?$filter=` | `GET /deviceManagement/managedDevices` | `DeviceManagementManagedDevices.Read.All` (delegated and application) | Yes | Needs an active Intune license. Some fields the mock exposes (encryption, signature age) were not checked against v1.0. |
| `get_signin_events` | `/v1.0/auditLogs/signIns?$filter=` | `GET /auditLogs/signIns` | `AuditLog.Read.All` and `Directory.Read.All` (delegated and application) | Yes | Delegated callers also need a role such as Reports Reader or Security Reader. Conditional access details additionally need `Policy.Read.ConditionalAccess` (or `Policy.Read.All`), otherwise `appliedConditionalAccessPolicies` is omitted. Docs advise a time-range `$filter`; only interactive sign-ins are returned by default. A `userPrincipalName` filter was not verified. |
| `get_hr_record` | `/mock/hr/records/{upn}` | Not Graph: an HR system | No Graph permission | n/a | The HR `reason` field is hidden from requesters outside the People team (ADR-0026). |
| `get_ticket` | `/mock/itsm/tickets/{id}` | Not Graph: an ITSM system | No Graph permission | n/a | |
| `search_policies` | local index | Not Graph: local retrieval | In a tenant, read access to the policy library (assumed) | n/a | |

`escalate` and `respond` make no directory calls.

## 6. Write operations (executor only)

| Request tool | Mock endpoint | Real call | Least-privileged permission | Verified | Notes |
|---|---|---|---|---|---|
| `request_group_add` | `POST /v1.0/groups/{id}/members/$ref` | Same | `GroupMember.ReadWrite.All` (delegated and application) for user members | Yes | Role-assignable groups also need `RoleManagement.ReadWrite.Directory` and a supported Entra role. Privileged groups are excluded by POL-ACC-5.1. Delegated callers also need a supported role (for example a group owner). |
| `request_guest_invite` | `POST /v1.0/invitations` | Same | `User.Invite.All` (delegated and application) | Yes | App-only calls fail if B2B invitations are disabled or restricted to administrators. Delegated callers need Guest Inviter, Directory Writers or User Administrator unless tenant defaults allow guests to be invited. The response carries a guest UPN of the form `name_domain#EXT#@tenant`, as the mock produces. |
| `request_guest_renewal` | `POST /mock/entra/guests/renew` | No equivalent verified | n/a | No | The invitation API can reset a guest's redemption status, which needs `User.ReadWrite.All`, but that is not an expiry extension. Mock only. |
| `request_external_share` | `POST /mock/sharepoint/external-shares` | No equivalent verified | n/a | No | Mock only. |
| `request_leaver_onedrive_access` | `POST /mock/onedrive/access-grants` | No equivalent verified | n/a | No | Mock only. |
| `start_onboarding_checklist` | `POST /mock/hr/checklists` | HR or ITSM workflow, not Graph | n/a | n/a | Mock only. |
| `start_offboarding_checklist` | `POST /mock/hr/checklists` | HR or ITSM workflow, not Graph | n/a | n/a | Mock only. |

## 7. Where the mock differs from a real tenant

1. The mock puts non-Graph properties under `x_mock`. Real Graph has no such object.
2. Site sharing setting, sensitivity label, guest expiry and renewal, external shares, OneDrive handover and checklists are mocks with no verified Graph equivalent.
3. Intune data needs a license, and I did not check every device field against v1.0.
4. Real sign-in logs have a retention limit, time-range filtering advice and an interactive-only default. The mock has none of these.
5. The mock never rate-limits or throttles.
6. Permission errors in a real tenant depend on consent and roles. The mock only checks the approval header on writes.
7. Approval state is in memory. A real deployment needs durable storage. (The web service now keeps a journal, ADR-0050.)

## 8. Decisions and open questions for the owner

- Do you accept D1 to D5, in particular application permissions for the read identity? **Owner answer (2026-12-24):** accepted.
- Should the fixtures define a separate Information Security approver group? Today `role:information_security` resolves to `SG-IT-SecApprovers` (ADR-0025 amendment). **Owner answer (2026-12-24):** no; keep the one group (ADR-0045).
- Is the HR `reason` visibility rule (People team only) acceptable, since the policies do not state it? **Owner answer (2026-12-24):** accepted.

## 9. Sources (read on 2026-12-05)

- https://learn.microsoft.com/graph/api/group-post-members
- https://learn.microsoft.com/graph/api/group-list-owners
- https://learn.microsoft.com/graph/api/group-list-members
- https://learn.microsoft.com/graph/api/invitation-post
- https://learn.microsoft.com/graph/api/signin-list
- https://learn.microsoft.com/graph/api/intune-devices-manageddevice-list
- https://learn.microsoft.com/graph/api/user-list
- https://learn.microsoft.com/graph/api/user-list-manager
- https://learn.microsoft.com/graph/permissions-reference
- https://devblogs.microsoft.com/microsoft365dev/controlling-app-access-on-specific-sharepoint-site-collections/
- https://devblogs.microsoft.com/microsoft365dev/sharepoint-now-supports-delegated-sites-selected-authentication/
