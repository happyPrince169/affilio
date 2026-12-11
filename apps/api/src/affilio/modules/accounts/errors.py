"""Account module errors (rendered through the standard error envelope)."""

from __future__ import annotations

from fastapi import status

from affilio.core.errors import AppError


class AutopilotSettingsError(AppError):
    """A Page's autopilot settings are inconsistent (R1)."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "autopilot_settings_invalid"


class ChannelProfileError(AppError):
    """A Page's profile names something it cannot (P1)."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "channel_profile_invalid"
