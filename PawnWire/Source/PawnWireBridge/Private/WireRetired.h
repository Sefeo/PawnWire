// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"

namespace PawnWire
{
// Numbers of requests whose answer is no longer kept. A repeat of one is refused, so it cannot act twice.
// Only a quick retry repeats a number, so the oldest is forgotten when the list is full.
struct FRetired
{
    static constexpr int32 Limit=4096;
    bool Contains(const FString& Id) const { return Seen.Contains(Id); }
    void Add(const FString& Id)
    {
        bool Known=false;
        Seen.Add(Id,&Known);
        if(Known) return;
        if(Order.Num()<Limit) { Order.Add(Id); return; }
        Seen.Remove(Order[Next]);
        Order[Next]=Id;
        Next=(Next+1)%Limit;
    }
private:
    TSet<FString> Seen;
    TArray<FString> Order;      // A ring once it is full.
    int32 Next=0;               // The oldest entry of the full ring.
};
}
