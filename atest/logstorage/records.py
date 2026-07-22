# Copyright 2026, The Android Open Source Project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Canonical internal data structures (records) for AnTS entities."""

import dataclasses
from typing import Any


@dataclasses.dataclass
class _AnTSRecordBase:
  """Base class providing dictionary-compatible access for AnTS records."""

  raw_data: dict[str, Any] = dataclasses.field(default_factory=dict)

  def get(self, key: str, default: Any = None) -> Any:
    return self.to_dict().get(key, default)

  def __getitem__(self, key: str) -> Any:
    return self.to_dict()[key]

  def update(self, other: Any = None, **kwargs: Any) -> None:
    """Update fields and raw_data like a dict."""
    if other is not None:
      if hasattr(other, 'items'):
        for k, v in other.items():
          self[k] = v
      elif hasattr(other, 'keys'):
        for k in other.keys():
          self[k] = other[k]
      else:
        for k, v in other:
          self[k] = v
    for k, v in kwargs.items():
      self[k] = v

  def __eq__(self, other: Any) -> bool:
    if isinstance(other, dict):
      return self.to_dict() == other
    if isinstance(other, self.__class__):
      return self.to_dict() == other.to_dict()
    return False


@dataclasses.dataclass(eq=False)
class InvocationRecord(_AnTSRecordBase):
  """Canonical internal representation of an AnTS Invocation."""

  invocation_id: str = ''
  build_id: str = ''
  build_target: str = ''
  branch: str = ''
  revision: str = ''
  status: str = ''
  scheduler_state: str = ''

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> 'InvocationRecord':
    """Create an InvocationRecord from either an AnTS V3 or V4 dictionary."""
    if not data:
      return cls()
    pb = data.get('primary_build', data.get('primaryBuild', {}))
    return cls(
        invocation_id=str(
            data.get('invocation_id', data.get('invocationId', ''))
        ),
        build_id=str(pb.get('build_id', pb.get('buildId', ''))),
        build_target=str(pb.get('build_target', pb.get('buildTarget', ''))),
        branch=str(pb.get('branch', '')),
        revision=str(data.get('revision', '')),
        status=str(data.get('status', data.get('state', ''))),
        scheduler_state=str(
            data.get('scheduler_state', data.get('schedulerState', ''))
        ),
        raw_data=data,
    )

  from_v3_dict = from_v4_dict = from_dict

  def to_dict(self) -> dict[str, Any]:
    """Return the raw dictionary representation for legacy serializers."""
    result = dict(self.raw_data) if self.raw_data else {}
    if self.invocation_id or 'invocationId' in result:
      result['invocationId'] = self.invocation_id
    if (
        self.build_id
        or self.build_target
        or self.branch
        or 'primaryBuild' in result
    ):
      pb = (
          dict(result.get('primaryBuild', {}))
          if isinstance(result.get('primaryBuild'), dict)
          else {}
      )
      if self.build_id or 'buildId' in pb:
        pb['buildId'] = self.build_id
      if self.build_target or 'buildTarget' in pb:
        pb['buildTarget'] = self.build_target
      if self.branch or 'branch' in pb:
        pb['branch'] = self.branch
      result['primaryBuild'] = pb
    if self.revision or 'revision' in result:
      result['revision'] = self.revision
    if self.status or 'status' in result:
      result['status'] = self.status
    if self.scheduler_state or 'schedulerState' in result:
      result['schedulerState'] = self.scheduler_state
    return result

  def __setitem__(self, key: str, value: Any) -> None:
    self.raw_data[key] = value
    if key in ('invocationId', 'invocation_id'):
      self.invocation_id = str(value)
    elif key in ('primaryBuild', 'primary_build') and isinstance(value, dict):
      if 'buildId' in value or 'build_id' in value:
        self.build_id = str(value.get('buildId', value.get('build_id', '')))
      if 'buildTarget' in value or 'build_target' in value:
        self.build_target = str(
            value.get('buildTarget', value.get('build_target', ''))
        )
      if 'branch' in value:
        self.branch = str(value.get('branch', ''))
    elif hasattr(self, key):
      setattr(self, key, str(value))
    elif key in ('schedulerState', 'scheduler_state'):
      self.scheduler_state = str(value)

  def update(self, other: Any = None, **kwargs: Any) -> None:
    """Update fields and raw_data like a dict."""
    if other is not None:
      if hasattr(other, 'items'):
        for k, v in other.items():
          self[k] = v
      elif hasattr(other, 'keys'):
        for k in other.keys():
          self[k] = other[k]
      else:
        for k, v in other:
          self[k] = v
    for k, v in kwargs.items():
      self[k] = v

  def __eq__(self, other: Any) -> bool:
    if isinstance(other, dict):
      return self.to_dict() == other
    if isinstance(other, InvocationRecord):
      return self.to_dict() == other.to_dict()
    return False


@dataclasses.dataclass(eq=False)
class WorkUnitRecord(_AnTSRecordBase):
  """Canonical internal representation of an AnTS WorkUnit."""

  work_unit_id: str = ''
  invocation_id: str = ''
  parent_id: str = ''
  name: str = ''
  type: str = ''

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> 'WorkUnitRecord':
    """Create a WorkUnitRecord from either an AnTS V3 or V4 dictionary."""
    if not data:
      return cls()
    return cls(
        work_unit_id=str(data.get('work_unit_id', data.get('id', ''))),
        invocation_id=str(
            data.get('invocation_id', data.get('invocationId', ''))
        ),
        parent_id=str(data.get('parent_id', data.get('parentId', ''))),
        name=str(data.get('name', data.get('description', ''))),
        type=str(data.get('type', '')),
        raw_data=data,
    )

  from_v3_dict = from_v4_dict = from_dict

  def to_dict(self) -> dict[str, Any]:
    """Return the raw dictionary representation for legacy serializers."""
    result = dict(self.raw_data) if self.raw_data else {}
    if self.work_unit_id or 'id' in result:
      result['id'] = self.work_unit_id
    if self.work_unit_id or 'workUnitId' in result:
      result['workUnitId'] = self.work_unit_id
    if self.invocation_id or 'invocationId' in result:
      result['invocationId'] = self.invocation_id
    if self.parent_id or 'parentId' in result:
      result['parentId'] = self.parent_id
    if self.name or 'description' in result:
      result['description'] = self.name
    if self.type or 'type' in result:
      result['type'] = self.type
    return result

  def __setitem__(self, key: str, value: Any) -> None:
    self.raw_data[key] = value
    if key in ('id', 'workUnitId', 'work_unit_id'):
      self.work_unit_id = str(value)
    elif key in ('invocationId', 'invocation_id'):
      self.invocation_id = str(value)
    elif key in ('parentId', 'parent_id'):
      self.parent_id = str(value)
    elif key in ('description', 'name'):
      self.name = str(value)
    elif hasattr(self, key):
      setattr(self, key, str(value))
