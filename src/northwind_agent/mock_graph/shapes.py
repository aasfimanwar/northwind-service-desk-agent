"""Turn stored records into Graph-shaped JSON.

Properties that real Graph has use Graph names. Everything else goes under ``x_mock`` so the
mock never presents a made-up property as if it were part of the real API.
"""

from datetime import datetime, timedelta

from northwind_agent.mock_graph.store import Json


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extras(record: Json, consumed: frozenset[str]) -> Json:
    return {k: v for k, v in sorted(record.items()) if k not in consumed and k != "fixture"}


_USER_CONSUMED = frozenset(
    {
        "id",
        "upn",
        "displayName",
        "jobTitle",
        "department",
        "officeLocation",
        "country",
        "accountEnabled",
        "userType",
        "employeeId",
        "managerUpn",
    }
)


def user_shape(user: Json) -> Json:
    return {
        "id": user["id"],
        "userPrincipalName": user["upn"],
        "displayName": user.get("displayName"),
        "mail": user.get("mail") or user["upn"],
        "jobTitle": user.get("jobTitle"),
        "department": user.get("department"),
        "officeLocation": user.get("officeLocation"),
        "country": user.get("country"),
        "accountEnabled": user.get("accountEnabled"),
        "userType": user.get("userType"),
        "employeeId": user.get("employeeId"),
        "x_mock": _extras(user, _USER_CONSUMED | {"mail"}),
    }


_GROUP_CONSUMED = frozenset(
    {
        "id",
        "displayName",
        "description",
        "classification",
        "groupType",
        "membershipRule",
        "owners",
        "members",
    }
)
_GROUP_TYPES = {"dynamic": ["DynamicMembership"], "m365": ["Unified"], "unified": ["Unified"]}


def group_shape(group: Json) -> Json:
    kind = str(group.get("groupType", "security")).casefold()
    return {
        "id": group["id"],
        "displayName": group["displayName"],
        "description": group.get("description"),
        "classification": group.get("classification"),
        "groupTypes": list(_GROUP_TYPES.get(kind, [])),
        "securityEnabled": kind in {"security", "dynamic"},
        "mailEnabled": kind in {"m365", "unified", "distribution"},
        "membershipRule": group.get("membershipRule"),
        "x_mock": _extras(group, _GROUP_CONSUMED),
    }


_SITE_CONSUMED = frozenset({"id", "name", "description"})


def site_shape(site: Json, domain: str) -> Json:
    return {
        "id": site["id"],
        "name": site["name"],
        "displayName": site["name"],
        "description": site.get("description"),
        "webUrl": f"https://{domain}/sites/{site['name']}",
        "x_mock": _extras(site, _SITE_CONSUMED),
    }


_DEVICE_CONSUMED = frozenset(
    {
        "id",
        "deviceName",
        "ownerUpn",
        "platform",
        "complianceState",
        "encryption",
        "jailbroken",
        "lastCheckInDays",
    }
)
_OWNER_TYPES = {"corporate": "company", "byod": "personal", "personal": "personal"}


def device_shape(device: Json, clock: datetime) -> Json:
    days = device.get("lastCheckInDays")
    jailbroken = device.get("jailbroken")
    return {
        "id": device["id"],
        "deviceName": device["deviceName"],
        "userPrincipalName": device.get("ownerUpn"),
        "operatingSystem": device.get("platform"),
        "complianceState": device.get("complianceState"),
        "isEncrypted": device.get("encryption"),
        "jailBroken": "Unknown" if jailbroken is None else ("True" if jailbroken else "False"),
        "lastSyncDateTime": None if days is None else iso(clock - timedelta(days=int(days))),
        "managedDeviceOwnerType": _OWNER_TYPES.get(str(device.get("managed")), "unknown"),
        "x_mock": _extras(device, _DEVICE_CONSUMED),
    }


_SIGNIN_CONSUMED = frozenset(
    {"id", "time", "userUpn", "app", "errorCode", "reason", "city", "country", "device"}
)


def signin_shape(signin: Json) -> Json:
    return {
        "id": signin["id"],
        "createdDateTime": signin.get("time"),
        "userPrincipalName": signin.get("userUpn"),
        "appDisplayName": signin.get("app"),
        "status": {"errorCode": signin.get("errorCode"), "failureReason": signin.get("reason")},
        "location": {"city": signin.get("city"), "countryOrRegion": signin.get("country")},
        "deviceDetail": {"displayName": signin.get("device")},
        "x_mock": _extras(signin, _SIGNIN_CONSUMED),
    }
