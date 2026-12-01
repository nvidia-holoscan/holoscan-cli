#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Keep the selected languages and the metadata.json files that describe them."""

import os
import shutil

LANGUAGES = {{ cookiecutter.language | tojson }}.split(",")

for language in ("cpp", "python"):
    if language not in LANGUAGES:
        shutil.rmtree(language)
if len(LANGUAGES) == 1:
    # One implementation: its metadata.json is at the application's root.
    os.remove(os.path.join(LANGUAGES[0], "metadata.json"))
else:
    # Each implementation has its own metadata.json, selected with --language.
    os.remove("metadata.json")
