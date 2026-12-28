// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireObservation.h"

namespace PawnWire
{
struct ITestRecorder : IRecorderModule
{
    TFunction<FObject(const FString&)> TestRequest;
};
}
