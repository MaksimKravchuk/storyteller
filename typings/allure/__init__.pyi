"""The allure API our tests use; allure ships no usable types (its labels are pytest marks at runtime)."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TypeVar

from allure_commons.types import AttachmentType, Severity
from pytest import MarkDecorator

attachment_type = AttachmentType
severity_level = Severity

_F = TypeVar("_F", bound=Callable[..., object])

def epic(*epics: str) -> MarkDecorator: ...
def feature(*features: str) -> MarkDecorator: ...
def story(*stories: str) -> MarkDecorator: ...
def severity(severity_level: Severity) -> MarkDecorator: ...
def title(test_title: str) -> Callable[[_F], _F]: ...
def step(title: str) -> AbstractContextManager[None]: ...
def attach(
    body: str | bytes,
    name: str | None = None,
    attachment_type: AttachmentType | None = None,
    extension: str | None = None,
) -> None: ...
