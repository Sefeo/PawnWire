// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once

// UE 5.8 declares the FX base types in the particle headers. UE 5.9 split them out.
// Both the live inspection and the recorded FX checks need the same definitions.
#if __has_include("FXSystemAsset.h")
#include "FXSystemAsset.h"
#else
#include "Particles/ParticleSystem.h"
#endif

#if __has_include("FXSystemComponent.h")
#include "FXSystemComponent.h"
#else
#include "Particles/ParticleSystemComponent.h"
#endif
