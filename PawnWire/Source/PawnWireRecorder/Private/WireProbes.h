// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireClip.h"
#include "WireListener.h"
#include "UObject/StrongObjectPtr.h"
#include "InputCoreTypes.h"

class UFXSystemComponent;
namespace PawnWire
{
class FRecorder;
struct FProbes
{
    // During manual Full over Lite each observer owns its cadence and caches.
    bool Manual=false;
    ECaptureView View(const FRecorder& R) const;
    bool Detailed(const FRecorder& R,FName Track) const;
    int32 EmitRow(FRecorder& R,FObservation E) const;
    void Lost(FRecorder& R,FName Track) const;
    FActorHooks::FConsumer& Consumer(FRecorder& R) const;
    TSet<TWeakObjectPtr<UActorComponent>> Effects;
    struct FTracked
    {
        TWeakObjectPtr<AActor> Actor;
        FString Name, Relation;
        FVector Position = FVector::ZeroVector;
        double Last = 0, Updated = 0;
        bool bMoving = false;
    };
    struct FWatch
    {
        TWeakObjectPtr<UObject> Object;
        TWeakFieldPtr<FProperty> Property;
        FString Last;
        int Priority = 0;
        double ChangedAt = 0;
    };
    // Fixed candidate set, one in-memory accumulator per point. No raw trajectory in clips.
    struct FTravel
    {
        TWeakObjectPtr<USceneComponent> Part, Parent;
        TWeakObjectPtr<AActor> Owner;
        FVector Last{}, Start{}, End{}, Relative{};
        double Wall=0, BeginWall=0, Time=0, First=0, LastMove=0, Path=0, Peak=0, Initial=0, Native=0, Closest=BIG_NUMBER;
        int Steps=0;
        bool bRoot=false, bBounds=false;
        FString Name, Component;
    };
    TArray<FTravel> Travel;
    void ConsiderChildren(FRecorder& R,AActor* A);
    void Consider(FRecorder& R,USceneComponent* Part,bool Root=false);
    void Measure(FRecorder& R,AActor* Destroyed=nullptr);
    void Flush(FRecorder& R,FName Reason);
    void Emit(FRecorder& R,FTravel& T,FName Reason);
    int TravelRows=0;
    TArray<FTracked> Actors;
    FVector Impact = FVector::ZeroVector;
    double NextVisualBaseline = 0, AimUntil = 0, NextWorldFX = 0;
    TWeakObjectPtr<AActor> Target;
    TMap<TWeakObjectPtr<USceneComponent>,FString> Visuals;
    void Presentation(FRecorder& R,TArray<UFXSystemComponent*>& Out);
    TArray<FWatch> Fields;
    TArray<TWeakObjectPtr<UActorComponent>> Abilities;
    TMap<FName,float> Axes, Previous;
    TSet<FName> Held;
    struct FStateValue
    {
        FString Value;
        TWeakPtr<FJsonObject> Baseline;
    };
    TMap<FString,FStateValue> States;
    bool bPrivate = false, bEdge = false;
    bool bDiscover = true;
    double NextAxis = 0, NextTrace = 0, Follow = 0, NextSample = 0, Baseline = 0;
    void Start(FRecorder& R);
    void Stop(FRecorder& R);
    void Components(FRecorder& R);
    void Track(FRecorder& R,AActor* A,FName Event);
    void Sample(FRecorder& R,APlayerController* PC,double Now);
    void Discover(FRecorder& R,APlayerController* PC);
    void State(FRecorder& R,APlayerController* PC,bool Refresh);
    void Aim(FRecorder& R,APlayerController* PC,double Now);
    void Changed(FRecorder& R,FName Track,const FString& Object,const FString& Field,const FString& Value,bool Refresh);
};
}
