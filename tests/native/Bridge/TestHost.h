// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"

#if WITH_DEV_AUTOMATION_TESTS
TSharedPtr<class FJsonObject> PawnWireObserveInput(UWorld* W,bool Reset);
TSharedPtr<FJsonObject> PawnWirePeerFixtures(bool Allowed);
TSharedPtr<FJsonObject> PawnWireOwnershipRead(UWorld& W);
bool PawnWireOwnershipRun(UWorld& W,const FString& Mode,TFunctionRef<FString()> Close);
uint64 PawnWireLabProbe(TFunction<void(int32)> Fault);
TSharedPtr<FJsonObject> PawnWireLabCounts();
TSharedPtr<FJsonObject> PawnWireLabMeshes(UWorld& World);
double PawnWireBenchmarkRemaining();
FString PawnWireWarmControl(const FString& Command);
FString PawnWireFixture(UWorld* World, const FString& Command);
// Makes a Blueprint that does not compile, or repairs it. Needs no Play world.
FString PawnWireBrokenBlueprint(bool Break);
TSharedPtr<FJsonObject> PawnWireMatchProbe(UWorld* Server,UWorld* Seat,UWorld* By,const TSharedPtr<FJsonObject>& Q);
#endif
