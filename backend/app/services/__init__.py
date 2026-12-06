"""Application services."""

__all__ = [
    "CameraDisabledError",
    "CameraNotFoundError",
    "EventProcessResult",
    "EventProcessor",
    "SecurityEngineUnavailableError",
]


def __getattr__(name: str):
    if name not in __all__:
        raise AttributeError(name)

    from app.services.event_processor import (
        CameraDisabledError,
        CameraNotFoundError,
        EventProcessResult,
        EventProcessor,
        SecurityEngineUnavailableError,
    )

    exports = {
        "CameraDisabledError": CameraDisabledError,
        "CameraNotFoundError": CameraNotFoundError,
        "EventProcessResult": EventProcessResult,
        "EventProcessor": EventProcessor,
        "SecurityEngineUnavailableError": SecurityEngineUnavailableError,
    }
    globals().update(exports)
    return exports[name]