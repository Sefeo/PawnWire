// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"

namespace PawnWire::Schema
{
inline bool Identifier(const FString& S)
{
    if (S.IsEmpty() || S.Len()>64) return false;
    for (TCHAR C:S) if (!FChar::IsAlnum(C) && C!='_' && C!='.') return false;
    return true;
}

inline bool Matches(const FString& Schema,const FObject& Data={},bool Partial=false)
{
    TArray<FString> Parts;
    Schema.ParseIntoArray(Parts,TEXT(","),false);
    if (Schema.IsEmpty()) Parts.Reset();
    if (Parts.Num()>8 || (Data && !Partial && Data->Values.Num()!=Parts.Num())) return false;
    int32 Found=0;
    TSet<FString> Seen;
    for (const auto& Part:Parts)
    {
        FString Key,Type;
        if (!Part.Split(TEXT(":"),&Key,&Type) || !Identifier(Key) || Seen.Contains(Key)) return false;
        Seen.Add(Key);
        EJson Tag=Type==TEXT("number")?EJson::Number:Type==TEXT("bool")?EJson::Boolean:
            Type==TEXT("string")?EJson::String:EJson::None;
        if (Tag==EJson::None) return false;
        if (!Data) continue;
        auto V=Data->TryGetField(Key);
        if (!V && Partial) continue;
        ++Found;
        if (!V || V->Type!=Tag || (Tag==EJson::Number && !FMath::IsFinite(V->AsNumber())) ||
            (Tag==EJson::String && V->AsString().Len()>128)) return false;
    }
    if (Data && Partial && Found!=Data->Values.Num()) return false;
    return true;
}
}
