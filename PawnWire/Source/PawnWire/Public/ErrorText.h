// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"

namespace PawnWire
{
// A message with one of these words is withheld whole. No allocation, so a log device
// may ask from any thread.
inline bool HasSecret(const TCHAR* Text)
{
    for (const TCHAR* Word : {TEXT("token"),TEXT("password"),TEXT("secret"),TEXT("authorization"),
        TEXT("cookie"),TEXT("key="),TEXT("://"),TEXT("@"),TEXT("chat")})
        if (FCString::Stristr(Text,Word)) return true;
    return false;
}

// Keeps only the last part of each drive path. The path has no reliable end, since folder
// names hold spaces and apostrophes, so it runs to a character no path can have. Everything
// up to the last separator in that run goes, and a little text after a path can go with it.
inline FString WithoutFolders(const FString& In)
{
    FString Out;
    int32 Kept=0;
    for (int32 I=0; I+2<In.Len(); ++I)
    {
        if (!FChar::IsAlpha(In[I]) || In[I+1]!=TEXT(':') || (In[I+2]!=TEXT('\\') && In[I+2]!=TEXT('/')) ||
            (I>0 && FChar::IsAlpha(In[I-1]))) continue;
        int32 End=I+3, Name=I+3;
        for (; End<In.Len(); ++End)
        {
            const TCHAR C=In[End];
            if (C==TEXT('"') || C==TEXT('<') || C==TEXT('>') || C==TEXT('|') || C==TEXT('?') || C==TEXT('*') ||
                C==TEXT(':') || C==TEXT('\r') || C==TEXT('\n') || C==TEXT('\t') ||
                (C==TEXT(' ') && End+1<In.Len() && In[End+1]==TEXT('/'))) break;
            if (C==TEXT('\\') || C==TEXT('/')) Name=End+1;
        }
        Out+=In.Mid(Kept,I-Kept);
        Out+=TEXT("<path>\\");
        Out+=In.Mid(Name,End-Name);
        Kept=End;
        I=End-1;
    }
    return Out+In.Mid(Kept);
}

// Log and exception text as it may leave the process: one line of at most 256 characters.
// FileNames keeps what a drive path ends in, for errors that name a file.
inline FString SanitizedError(const FString& In,bool bFileNames=false)
{
    if (HasSecret(*In)) return TEXT("[redacted]");
    const FString Out=bFileNames ? WithoutFolders(In) : In;
    if (Out.Contains(TEXT(":\\")) || Out.Contains(TEXT(":/"))) return TEXT("[redacted]");
    return Out.Left(256).Replace(TEXT("\r"),TEXT(" ")).Replace(TEXT("\n"),TEXT(" "));
}
}
