// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
#include "InputCoreTypes.h"

namespace PawnWire
{
// The keyboard and mouse buttons which `key` presses. Escape, the console key, function keys,
// modifiers and anything analog or on a gamepad are refused.
inline bool PlainButton(const FKey& Key)
{
    if (!Key.IsValid() || Key.IsAnalog() || Key.IsGamepadKey() || Key.IsModifierKey() ||
        Key==EKeys::Escape || Key==EKeys::Tilde || Key==EKeys::AnyKey) return false;
    const FString Name=Key.ToString();
    return !(Name.StartsWith(TEXT("F")) && Name.Mid(1).IsNumeric());
}

// The buttons which `inputs` holds. cli/input_rules.py lists the same names.
inline bool HeldButton(const FKey& Key)
{
    static const TSet<FKey> Pad={
        EKeys::Gamepad_LeftShoulder,EKeys::Gamepad_RightShoulder,EKeys::Gamepad_LeftThumbstick,
        EKeys::Gamepad_RightThumbstick,EKeys::Gamepad_FaceButton_Bottom,EKeys::Gamepad_FaceButton_Top,
        EKeys::Gamepad_FaceButton_Left,EKeys::Gamepad_FaceButton_Right,EKeys::Gamepad_DPad_Left,
        EKeys::Gamepad_DPad_Right,EKeys::Gamepad_DPad_Up,EKeys::Gamepad_DPad_Down};
    if (Pad.Contains(Key)) return true;
    if (Key.IsModifierKey()) return Key!=EKeys::LeftCommand && Key!=EKeys::RightCommand;
    // With another keyboard layout the engine names some punctuation keys by their one character, such as a
    // Cyrillic letter. Only the standard names are held, so the CLI can list them on every machine.
    const FString Name=Key.ToString();
    if (Name.Len()==1 && (Name[0]<TEXT('A') || Name[0]>TEXT('Z'))) return false;
    // Not bindable: deprecated keys and Enhanced Input's virtual ComboKey, which nobody can press.
    return PlainButton(Key) && Key!=EKeys::MouseScrollUp && Key!=EKeys::MouseScrollDown &&
        !Key.IsTouch() && !Key.IsGesture() && Key.IsBindableToActions();
}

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
    // input_rules.py applies the same limit. `key` and strokes stop at 300.
    static constexpr int32 MaxTicks=1200;
    int32 Length=0;
    TArray<FInterval> Intervals;

    static bool Integer(const FObject& Q,const TCHAR* Name,int32& Out)
    {
        double N;
        if (!Q->HasTypedField<EJson::Number>(Name) || !Q->TryGetNumberField(Name,N) ||
            !(N>=0 && N<=MaxTicks) || int32(N)!=N) return false;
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
            const FKey Key=Name.Len()<=64 ? FKey(FName(*Name,FNAME_Find)) : FKey();
            if (!Key.IsValid() || (!Axis && !HeldButton(Key))) return TEXT("unsupported_control");
            int32 Start,Count;
            double Value=1;
            if (C->Values.Num()!=(Axis?4:3) || !Integer(C,TEXT("start"),Start) ||
                !Integer(C,TEXT("ticks"),Count) || !Count || Start+Count>Length) return TEXT("invalid_interval");
            if (Axis && (!C->HasTypedField<EJson::Number>(TEXT("value")) || !C->TryGetNumberField(TEXT("value"),Value) ||
                !(Value>=(Name.EndsWith(TEXT("TriggerAxis"))?0.:-1.) && Value<=1))) return TEXT("invalid_axis");
            for (const auto& Other:Intervals)
            {
                if (Other.Key!=Key) continue;
                if (Start<Other.End && Other.First<Start+Count) return TEXT("overlapping_inputs");
                // One axis may change its value at a touching point. A button cannot be pressed again there.
                if (!Axis && (Start==Other.End || Other.First==Start+Count)) return TEXT("touching_inputs");
            }
            Intervals.Add(FInterval{Key,Start,Start+Count,Axis,float(Value)});
        }
        return {};
    }
};
}
