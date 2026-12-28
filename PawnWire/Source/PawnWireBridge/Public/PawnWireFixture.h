// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PawnWireAdapter.h"

namespace PawnWire
{
// Keep the returned token and unregister it in ShutdownModule.
// Setup is never reachable through adapter read/wait. A fixture owns its
// test resources and must release them on reset, world end and unload.
struct FFixture
{
    FString Name, Args, Fields;
    FQuery Execute;
};
uint64 RegisterFixture(FFixture Fixture);
PAWNWIREBRIDGE_API void UnregisterFixture(uint64 Token);

// How RegisterFixture reaches PawnWire. The rules in PawnWireAdapter.h apply.
PAWNWIREBRIDGE_API uint64 AddFixture(int32 Header, FFixture* Fixture);
inline uint64 RegisterFixture(FFixture Fixture) { return AddFixture(PAWNWIRE_ADAPTER_VERSION, &Fixture); }
}
