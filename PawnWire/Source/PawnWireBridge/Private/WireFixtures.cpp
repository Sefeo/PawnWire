// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireFixtures.h"
#include "WireSchema.h"
#include "WireVersions.h"

namespace PawnWire
{
static uint64 RevisionCounter=0;
static TMap<uint64,FFixture> Helpers;

// Why a fixture cannot be registered. Empty when it can.
static FString Problem(const FFixture& H)
{
    if(!Schema::Identifier(H.Name) || !H.Name.Contains(TEXT(".")))
        return TEXT("the name needs a dot and up to 64 letters, digits, '_' or '.', such as board.reset");
    if(!H.Execute) return TEXT("a fixture needs its Execute function");
    if(!Schema::Matches(H.Args) || !Schema::Matches(H.Fields))
        return TEXT("arguments and fields must be up to 8 different name:type pairs separated by commas, with type number, bool or string");
    if(Helpers.Num()>=32) return TEXT("32 fixtures are registered, and that is the limit");
    for(const auto& Pair:Helpers) if(Pair.Value.Name==H.Name) return TEXT("another fixture has this name");
    return {};
}

uint64 AddFixture(int32 Header,FFixture* H)
{
    const void* Caller=PLATFORM_RETURN_ADDRESS();
    if(!Accept(Header,Caller,Header==PAWNWIRE_ADAPTER_VERSION ? &H->Name : nullptr,[&]{ return Problem(*H); })) return 0;
    Helpers.Add(++RevisionCounter,MoveTemp(*H));
    return RevisionCounter;
}

void UnregisterFixture(uint64 Token)
{
    check(IsInGameThread());
    if(Helpers.Remove(Token)) ++RevisionCounter;
}
FObject FFixtures::Fixtures()
{
    auto R=MakeShared<FJsonObject>();
    for(const auto& P:Helpers) R->SetStringField(P.Value.Name,P.Value.Args);
    R->SetNumberField(TEXT("revision"),RevisionCounter);
    return R;
}
FObject FFixtures::Setup(UWorld& W,FObject Q,bool ValidateOnly)
{
    double Revision;
    if(!Q->TryGetNumberField(TEXT("revision"),Revision) || Revision!=RevisionCounter)
        return Status(TEXT("fixture_changed"));
    for(const auto& P:Helpers)
    {
        if(P.Value.Name!=Field(Q,TEXT("name"))) continue;
        const FObject* Args=nullptr;
        if(!Q->TryGetObjectField(TEXT("args"),Args) || !Args || !*Args || !Schema::Matches(P.Value.Args,*Args))
            return Status(TEXT("invalid_fixture_args"));
        auto R=Status(TEXT("ok"));
        if(!ValidateOnly)
        {
            auto Data=P.Value.Execute(W,*Args);
            if(!Data || !Schema::Matches(P.Value.Fields,Data)) return Status(TEXT("fixture_failed"));
            R->SetObjectField(TEXT("fields"),Data);
        }
        return R;
    }
    return Status(TEXT("unknown_fixture"));
}

}
