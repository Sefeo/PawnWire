// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "PawnWireFixture.h"
namespace PawnWire
{
struct FFixtures
{
    static FObject Fixtures();
    static FObject Setup(UWorld&,FObject,bool);
};
}
