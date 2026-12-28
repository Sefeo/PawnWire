// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "PawnWireAdapter.h"

namespace PawnWire
{
struct FCaptureReport
{
    uint64 Token;
    FString Name;
    FSharedReportTarget Target;
};
PAWNWIRE_API const TArray<FCaptureReport>& CaptureReports();
PAWNWIRE_API FValues ReportNames();
PAWNWIRE_API FValues ReportDescriptors();
PAWNWIRE_API FObject ReportRouteError(const FString& Name);
PAWNWIRE_API FObject MissingInspectionActor(const FString& Handle);
PAWNWIRE_API bool HasReport(const FString& Name);
PAWNWIRE_API FObject InspectActor(const AActor& Actor, const FString& Report);
// The project's own values of any object, as InspectActor lists an actor's.
PAWNWIRE_API FObject InspectValues(const UObject& Object);
}
