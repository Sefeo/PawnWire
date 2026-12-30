// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "InputCoreTypes.h"

namespace PawnWire
{
// A bounded list in request order. The last tick is exclusive.
struct FInputSchedule
{
    struct FInterval
    {
        FKey Key;
        int32 First, End;
        bool Axis;
        float Value;
    };
    int32 Length=0;
    TArray<FInterval> Intervals;

    static bool Integer(const FObject& Q,const TCHAR* Name,int32& Out)
    {
        double N;
        if (!Q->HasTypedField<EJson::Number>(Name) || !Q->TryGetNumberField(Name,N) ||
            !(N>=0 && N<=300) || int32(N)!=N) return false;
        Out=int32(N);
        return true;
    }

    // FJsonObject keeps only the last value of a repeated member. Check the
    // original submit before any batch step can run, including escaped names.
    static bool UniqueFields(const FString& Message)
    {
        auto Reader=TJsonReaderFactory<>::Create(Message);
        TArray<TSet<FString>> Names;
        EJsonNotation Kind;
        while (Reader->ReadNext(Kind))
        {
            if (Kind==EJsonNotation::Error) return false;
            if (Kind==EJsonNotation::ObjectEnd) { Names.Pop(); continue; }
            const FString& Name=Reader->GetIdentifier();
            if (!Name.IsEmpty() && Names.Num())
            {
                if (Names.Last().Contains(Name)) return false;
                Names.Last().Add(Name);
            }
            if (Kind==EJsonNotation::ObjectStart) Names.AddDefaulted();
        }
        return Names.IsEmpty();
    }

    FString Compile(const FObject& Q)
    {
        static const TSet<FString> Fields={
            TEXT("test"),TEXT("target"),TEXT("controls"),TEXT("ticks"),TEXT("timeout"),TEXT("watch"),
            TEXT("cmd"),TEXT("ticket"),TEXT("protocol"),TEXT("op"),TEXT("id"),TEXT("expected_world")};
        static const TSet<FString> Buttons={
            TEXT("W"),TEXT("A"),TEXT("S"),TEXT("D"),TEXT("Q"),TEXT("E"),TEXT("R"),TEXT("F"),
            TEXT("SpaceBar"),TEXT("LeftShift"),TEXT("Gamepad_LeftShoulder"),TEXT("Gamepad_RightShoulder"),
            TEXT("Gamepad_LeftThumbstick"),TEXT("Gamepad_RightThumbstick"),TEXT("Gamepad_FaceButton_Bottom"),
            TEXT("Gamepad_FaceButton_Top"),TEXT("Gamepad_FaceButton_Left"),TEXT("Gamepad_FaceButton_Right"),
            TEXT("Gamepad_DPad_Left"),TEXT("Gamepad_DPad_Right"),TEXT("Gamepad_DPad_Up"),TEXT("Gamepad_DPad_Down")};
        static const TSet<FString> Axes={TEXT("Gamepad_LeftX"),TEXT("Gamepad_LeftY"),TEXT("Gamepad_RightX"),
            TEXT("Gamepad_RightY"),TEXT("Gamepad_LeftTriggerAxis"),TEXT("Gamepad_RightTriggerAxis")};
        for (const auto& P:Q->Values) if (!Fields.Contains(FString(P.Key))) return TEXT("invalid_inputs");
        const FValues* List=nullptr;
        if (!Integer(Q,TEXT("ticks"),Length) || !Length || !Q->TryGetArrayField(TEXT("controls"),List) ||
            List->IsEmpty() || List->Num()>16) return TEXT("invalid_inputs");
        for (const auto& Item:*List)
        {
            if (Item->Type!=EJson::Object) return TEXT("invalid_control");
            const auto C=Item->AsObject();
            const FString Name=Field(C,TEXT("key"));
            const bool Axis=Axes.Contains(Name);
            if (!Axis && !Buttons.Contains(Name)) return TEXT("unsupported_control");
            int32 Start,Count;
            double Value=1;
            if (C->Values.Num()!=(Axis?4:3) || !Integer(C,TEXT("start"),Start) ||
                !Integer(C,TEXT("ticks"),Count) || !Count || Start+Count>Length) return TEXT("invalid_interval");
            if (Axis && (!C->HasTypedField<EJson::Number>(TEXT("value")) || !C->TryGetNumberField(TEXT("value"),Value) ||
                !(Value>=(Name.EndsWith(TEXT("TriggerAxis"))?0.:-1.) && Value<=1))) return TEXT("invalid_axis");
            const FKey Key{FName(*Name)};
            if (!Key.IsValid()) return TEXT("unsupported_control");
            for (const auto& Other:Intervals)
                if (Other.Key==Key && Start<Other.End && Other.First<Start+Count) return TEXT("overlapping_inputs");
            Intervals.Add(FInterval{Key,Start,Start+Count,Axis,float(Value)});
        }
        return {};
    }
};
}
