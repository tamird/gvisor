#!/bin/bash

# Copyright 2026 The gVisor Authors.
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

set -euo pipefail

image=$1
init_image=$2
template=$3
config=$(jq -er '.config.digest | strings | select(length > 0)')

# Docker can change the manifest format on push while preserving the config.
digest=$(docker manifest inspect --verbose "$image" | jq -er --arg config "$config" '
  if type == "array" then
    error("expected a single-platform image")
  elif (.OCIManifest // .SchemaV2Manifest).config.digest != $config then
    error("published image differs from this build. Run make webhook-push")
  else
    .Descriptor.digest | strings | select(length > 0)
  end')

sed -e "s|%WEBHOOK%|$image@$digest|g" -e "s|%INIT%|$init_image|g" "$template" > "${template%.in}"
