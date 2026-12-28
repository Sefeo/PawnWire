// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "Serialization/JsonSerializer.h"

namespace PawnWire
{
// Reads text that can come from outside: a request, a clip's files or an adapter file.
// Unreal frees each nested value inside the one around it. A manifest of 150,000 levels, 0.3 MB, overflowed the stack
// and ended the editor, so nesting is counted before Unreal sees the text. Brackets inside a string do not count.
// Real files and requests stay below 10 levels.
inline bool ReadJson(const FString& Text,TSharedPtr<FJsonObject>& Out)
{
    static constexpr int32 MaxDepth=64;
    int32 Depth=0;
    bool Quoted=false;
    for (int32 I=0; I<Text.Len(); ++I)
    {
        const TCHAR C=Text[I];
        if (Quoted)
        {
            if (C=='\\') ++I;
            else if (C=='"') Quoted=false;
        }
        else if (C=='"') Quoted=true;
        else if (C=='{' || C=='[') { if (++Depth>MaxDepth) return false; }
        else if (C=='}' || C==']') Depth=FMath::Max(0,Depth-1);
    }
    return FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text),Out) && Out.IsValid();
}
}
