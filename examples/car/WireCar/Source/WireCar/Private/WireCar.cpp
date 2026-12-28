// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnWireAdapter.h"
#include "ChaosWheeledVehicleMovementComponent.h"
#include "Engine/World.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "Modules/ModuleManager.h"

using namespace PawnWire;

// Gear, engine speed and wheel contact exist only behind C++ functions, so no property read can reach them.
class FWireCar final : public IModuleInterface
{
    FRegistrations Registered;

    static const UChaosWheeledVehicleMovementComponent* Vehicle(const AActor* Actor)
    {
        return Actor ? Actor->FindComponentByClass<UChaosWheeledVehicleMovementComponent>() : nullptr;
    }

    // One reader for both routes, so a live answer and a recorded one always mean the same.
    static FFields Drivetrain(const AActor& Car)
    {
        const auto* Move=Vehicle(&Car);
        if (!Move) return {};
        int32 Grounded=0;
        for (int32 I=0; I<Move->GetNumWheels(); ++I) Grounded+=Move->GetWheelState(I).bInContact;
        auto Data=MakeShared<FJsonObject>();
        Data->SetStringField(TEXT("pawn"),Car.GetName());
        Data->SetNumberField(TEXT("gear"),Move->GetCurrentGear());
        Data->SetNumberField(TEXT("engine_rpm"),FMath::RoundToInt(Move->GetEngineRotationSpeed()));
        Data->SetNumberField(TEXT("wheels_grounded"),Grounded);
        Data->SetNumberField(TEXT("wheels"),Move->GetNumWheels());
        return Data;
    }

    static const APawn* Driven(const UWorld& World)
    {
        const auto* Player=World.GetFirstPlayerController();
        const APawn* Pawn=Player && Player->IsLocalController() ? Player->GetPawn() : nullptr;
        return Vehicle(Pawn) ? Pawn : nullptr;
    }

public:
    void StartupModule() override
    {
        // Read on demand: adapter read car.drivetrain, or bind and expect in a case.
        FCapability Fact;
        Fact.Name=TEXT("car.drivetrain");
        Fact.Kind=TEXT("fact");
        Fact.Meaning=TEXT("The driven car now. gear: -1 reverse, 0 neutral or between two gears, 1 and up forward. engine_rpm: turns per minute. "
            "wheels_grounded: how many of its wheels touch something.");
        Fact.Fields=TEXT("pawn:string,gear:number,engine_rpm:number,wheels_grounded:number,wheels:number");
        Fact.Query=[](UWorld& World,const FFields&)->FFields {
            const APawn* Car=Driven(World);
            return Car ? Drivetrain(*Car) : FFields();
        };
        Registered.Add(MoveTemp(Fact));

        // Recorded in clips on its own, about twice a second, so a player needs no agent to keep it.
        Registered.AddCaptureReport(TEXT("car.telemetry"),[](const AActor& Car) { return Drivetrain(Car); },
            TEXT("WheeledVehiclePawn"),
            [](const UWorld& World,bool&)->const AActor* { return Driven(World); });
    }
    void ShutdownModule() override { Registered.Reset(); }
};
IMPLEMENT_MODULE(FWireCar,WireCar)
