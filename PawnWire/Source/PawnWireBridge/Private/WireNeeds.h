// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireSource.h"

namespace PawnWire
{
// What each query, run test and plan step needs, by its wire name.
// A name that is not listed needs a Character, so a forgotten command refuses and cannot crash.
// Conditions and read fields have their own need. See FieldNeed.
inline ENeed CommandNeed(const FString& Name)
{
    static const TMap<FString,ENeed> Table={
        {TEXT("describe"),ENeed::Player},
        {TEXT("ui"),ENeed::Player},
        {TEXT("click"),ENeed::Player},
        {TEXT("hud"),ENeed::Player},
        {TEXT("shot"),ENeed::Player},
        {TEXT("wait"),ENeed::Player},
        {TEXT("key"),ENeed::Player},
        {TEXT("guard"),ENeed::Pawn},
        {TEXT("inputs"),ENeed::Pawn},
        {TEXT("mouse"),ENeed::Player},
        {TEXT("stroke"),ENeed::Player},
        {TEXT("do"),ENeed::Player},
        {TEXT("action"),ENeed::Player},
        {TEXT("until"),ENeed::Player},
        {TEXT("read"),ENeed::Player},
        {TEXT("adapter"),ENeed::Player},
        {TEXT("finish_series"),ENeed::Player},
        {TEXT("if"),ENeed::Player},
        {TEXT("else"),ENeed::Player},
        {TEXT("end"),ENeed::Player},
        {TEXT("nearby"),ENeed::Player},
        {TEXT("instances"),ENeed::Player},
        {TEXT("find"),ENeed::Player},
        {TEXT("object"),ENeed::Player},
        {TEXT("observe"),ENeed::Player},
        {TEXT("state"),ENeed::Player},
        {TEXT("inspect"),ENeed::Player},
        {TEXT("expect"),ENeed::Player},
        {TEXT("bind"),ENeed::Player},
        {TEXT("sample"),ENeed::Player},
    };
    const ENeed* Found=Table.Find(Name);
    return Found ? *Found : ENeed::Character;
}

inline bool PauseControl(const FString& Operation)
{
    return Operation==TEXT("hold") || Operation==TEXT("resume");
}

inline ENeed SetupNeed(const FString& Operation)
{
    return Operation==TEXT("prepare") || PauseControl(Operation) || Operation==TEXT("set") || Operation==TEXT("invoke") ? ENeed::Pawn : ENeed::Character;
}

// A condition or read field. An unknown name needs nothing here, so that its reader can reject it.
inline ENeed FieldNeed(const FString& Name)
{
    if (Name==TEXT("grounded") || Name==TEXT("falling")) return ENeed::Character;
    static const TSet<FString> Motion={TEXT("x"),TEXT("y"),TEXT("z"),TEXT("vx"),TEXT("vy"),TEXT("vz"),
        TEXT("speed"),TEXT("pos"),TEXT("velocity")};
    return Motion.Contains(Name) ? ENeed::Pawn : ENeed::Player;
}
}
