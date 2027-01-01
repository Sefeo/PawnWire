// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireAdapters.h"
#include "WireObservation.h"
#include "UObject/UObjectBase.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerState.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/Pawn.h"
#include "Components/ActorComponent.h"
#include "Serialization/JsonSerializer.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "HAL/FileManager.h"

#include "WireSchema.h"
#include "WireJson.h"
#include "WireVersions.h"
#include "Windows/WindowsHWrapper.h"

namespace PawnWire
{
static TMap<uint64,FCapability> Registry;
static uint64 RevisionCounter=0;
static FAdapters* ActiveAdapters=nullptr;
static TMap<uint64,FDetach> PeerCleanup;
static uint64 PeerSerial=0;

const TMap<uint64,FCapability>& FAdapters::Capabilities() { return Registry; }
uint64 FAdapters::CurrentRevision() { return RevisionCounter; }

// Refused registrations by module and name, until the same one succeeds.
static TMap<FString,FString> Refusals;

// The module that holds an address, such as WireExample for UnrealEditor-WireExample.dll.
static FString ModuleAt(const void* Address)
{
    HMODULE Handle=nullptr;
    WCHAR Path[1024]={};
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
        static_cast<LPCWSTR>(Address),&Handle) || !GetModuleFileNameW(Handle,Path,UE_ARRAY_COUNT(Path)-1)) return TEXT("unknown module");
    FString Name=FPaths::GetBaseFilename(Path);
    Name.RemoveFromStart(TEXT("UnrealEditor-"));
    int32 End;
    if (Name.FindChar('-',End)) Name.LeftInline(End);    // A configuration or a Live Coding suffix.
    return Name;
}

static void Refuse(const FString& Key,const FString& Text)
{
    UE_LOG(LogTemp,Error,TEXT("PawnWire refused an adapter. %s"),*Text);
    if (Refusals.Num()<64) Refusals.Add(Key,Text);
}

void RefuseHeader(int32 Header,const void* Caller)
{
    const FString Module=ModuleAt(Caller);
    if (Refusals.Contains(Module)) return;    // Once for all of its registrations.
    Refuse(Module,FString::Printf(TEXT("%s: built with adapter header %d, but this PawnWire has %d. Rebuild the project."),
        *Module,Header,PAWNWIRE_ADAPTER_VERSION));
}

bool Accept(int32 Header,const void* Caller,const FString* Name,TFunctionRef<FString()> Reason)
{
    check(IsInGameThread());
    if (Header!=PAWNWIRE_ADAPTER_VERSION) { RefuseHeader(Header,Caller); return false; }
    const FString Module=ModuleAt(Caller), Key=Module+TEXT("|")+*Name;
    const FString Why=Reason();
    if (Why.IsEmpty()) { Refusals.Remove(Key); Refusals.Remove(Module); return true; }
    Refuse(Key,FString::Printf(TEXT("%s: %s: %s"),*Module,Name->IsEmpty() ? TEXT("(no name)") : *Name->Left(64),*Why));
    return false;
}

TArray<FString> FAdapters::Refused()
{
    TArray<FString> Out;
    Refusals.GenerateValueArray(Out);
    return Out;
}

static const TCHAR* FieldRule=TEXT("must be up to 8 different name:type pairs separated by commas, with type number, bool or string");

// Why a capability cannot be registered. Empty when it can.
static FString Problem(const FCapability& C)
{
    if (C.Kind.IsEmpty() && C.Binding==TEXT("pawn.tags"))
        return TEXT("tags need the pawn scope and 1 to 7 pairs of a field name and an actor tag, each of letters, digits, '_' or '.'");
    if (!Schema::Identifier(C.Name) || !C.Name.Contains(TEXT(".")))
        return TEXT("the name needs a dot and up to 64 letters, digits, '_' or '.', such as board.order");
    if (Registry.Num()>=64) return TEXT("64 capabilities are registered, and that is the limit");
    if (C.Version!=1) return FString::Printf(TEXT("version %d is unknown, only 1 exists"),C.Version);
    if (C.Meaning.Len()>256) return FString::Printf(TEXT("the meaning has %d characters, and the limit is 256"),C.Meaning.Len());
    if (!Schema::Matches(C.Fields)) return FString(TEXT("the fields "))+FieldRule;
    if (!Schema::Matches(C.Args)) return FString(TEXT("the arguments "))+FieldRule;
    if (C.ResolveSubject && (C.Kind!=TEXT("fact") || !C.Query || C.bMultiplayer))
        return TEXT("ResolveSubject needs a fact with Query and without bMultiplayer");
    if (C.Kind==TEXT("action"))
        return Schema::Identifier(C.Mapping) && !C.Query && !C.Subscribe ? TEXT("") :
            TEXT("an action needs the name of an Input Action as its mapping, and neither Query nor Subscribe");
    if (C.Kind==TEXT("event"))
        return C.Subscribe && !C.Query && !C.Fields.IsEmpty() ? TEXT("") : TEXT("an event needs fields and Subscribe, and no Query");
    if (C.Kind!=TEXT("fact")) return FString::Printf(TEXT("the kind is '%s', not event, fact or action"),*C.Kind.Left(32));
    if (C.Fields.IsEmpty() || (!C.Query && !C.Subscribe)) return TEXT("a fact needs fields and a Query or Subscribe");
    if (C.Subscribe && !C.Args.IsEmpty()) return TEXT("a fact with Subscribe takes no arguments");
    return {};
}

static uint64 Admit(FCapability&& C)
{
    Registry.Add(++RevisionCounter,MoveTemp(C));
    return RevisionCounter;
}

uint64 AddCapability(int32 Header,FCapability* C)
{
    const void* Caller=PLATFORM_RETURN_ADDRESS();
    return Accept(Header,Caller,Header==PAWNWIRE_ADAPTER_VERSION ? &C->Name : nullptr,[&]{ return Problem(*C); }) ? Admit(MoveTemp(*C)) : 0;
}

void UnregisterCapability(uint64 Token)
{
    check(IsInGameThread());
    if (!Registry.Contains(Token)) return;
    if (ActiveAdapters) ActiveAdapters->Reset();
    auto Removed=MoveTemp(PeerCleanup);
    PeerCleanup.Reset();
    if (UObjectInitialized()) for(auto& Pair:Removed) Pair.Value();
    Registry.Remove(Token);
    ++RevisionCounter;
}

const FCapability* FAdapters::ResolveCapability(const FString& Name)
{
    FCapability* Match=nullptr;
    for (auto& P:Registry) if (P.Value.Name==Name)
    {
        if (Match) return nullptr;
        Match=&P.Value;
    }
    return Match;
}

FDetach FAdapters::ObservePeer(UWorld& W,const FString& Name,FPublish Publish)
{
    auto* C=ResolveCapability(Name);
    if(!C || !C->bMultiplayer || !C->Subscribe || C->Kind!=TEXT("event")) return {};
    const uint64 Key=++PeerSerial;
    auto Off=C->Subscribe(W,[Key,Name,Publish](FObject Data){
        if(!IsInGameThread() || !PeerCleanup.Contains(Key)) return;
        auto* Current=ResolveCapability(Name);
        Publish(Current && Data && Schema::Matches(Current->Fields,Data) ? Data : FObject());
    });
    if(!Off) return {};
    PeerCleanup.Add(Key,[Off=MoveTemp(Off),Publish]() mutable { Off(); Publish({}); });
    return [Key]{
        FDetach Remove;
        if(PeerCleanup.RemoveAndCopyValue(Key,Remove)) Remove();
    };
}

void FillPawnTags(int32 Header,FCapability* Out,FString* Name,FString* Meaning,TMap<FString,FString>* Pairs)
{
    if (Header!=PAWNWIRE_ADAPTER_VERSION) return RefuseHeader(Header,PLATFORM_RETURN_ADDRESS());
    // Without a kind it is refused when it is registered, and the refusal can name it.
    Out->Name=*Name;
    Out->Binding=TEXT("pawn.tags");
    TMap<FString,FString> Tags=MoveTemp(*Pairs);
    if (Tags.IsEmpty() || Tags.Num()>7) return;
    FCapability C=*Out;
    C.Meaning=MoveTemp(*Meaning);
    C.Kind=TEXT("fact");
    C.Fields=TEXT("pawn:string");
    Tags.KeySort([](const FString& A,const FString& B){return A<B;});
    for (const auto& P:Tags)
    {
        if (!Schema::Identifier(P.Key) || P.Key==TEXT("pawn") || !Schema::Identifier(P.Value)) return;
        C.CaptureTags.Add(P.Key,FName(*P.Value));
        C.Fields+=TEXT(",")+P.Key+TEXT(":bool");
        C.Binding+=TEXT(" ")+P.Key+TEXT("=")+P.Value;
    }
    C.Query=[Tags=MoveTemp(Tags)](UWorld& W,const FObject&)->FObject {
        auto* PC=W.GetFirstPlayerController();
        APawn* Pawn=PC && PC->IsLocalController()?PC->GetPawn():nullptr;
        if (!IsValid(Pawn)) return {};
        auto Data=MakeShared<FJsonObject>();
        Data->SetStringField(TEXT("pawn"),Pawn->GetName());
        for (const auto& P:Tags) Data->SetBoolField(P.Key,Pawn->ActorHasTag(FName(*P.Value)));
        return Data;
    };
    *Out=MoveTemp(C);
}

UObject* FAdapters::PropertySubject(UWorld& W,const FString& Scope,const FString& Component)
{
    if (Scope==TEXT("game_state")) return W.GetGameState();
    auto* PC=W.GetFirstPlayerController();
    if (!IsValid(PC) || !PC->IsLocalController()) return nullptr;
    if (Scope==TEXT("controller")) return PC;
    if (Scope==TEXT("player_state")) return PC->GetPlayerState<APlayerState>();
    APawn* Pawn=PC->GetPawn();
    if (Scope==TEXT("pawn")) return Pawn;
    if (!IsValid(Pawn)) return nullptr;
    UActorComponent* Found=nullptr;
    for (UActorComponent* Part:Pawn->GetComponents())
    {
        if (!IsValid(Part) || Part->GetName()!=Component) continue;
        if (Found) return nullptr;
        Found=Part;
    }
    return Found;
}

void FAdapters::Load()
{
    ActiveAdapters=this;
    const auto Dir=FPaths::ProjectDir()/TEXT(".pawnwire/adapters");
    auto& IO=IFileManager::Get();
    TArray<FString> Names;
    IO.FindFiles(Names,*(Dir/TEXT("*.json")),true,false);
    Names.Sort();
    if (Names.Num()>32) { Errors.Add(TEXT("too_many_files")); return; }
    for (const auto& File:Names)
    {
        FString Text;
        FObject D;
        const auto Path=Dir/File;
        if (IO.FileSize(*Path)>8192 || !FFileHelper::LoadFileToString(Text,*Path) || !ReadJson(Text,D))
        { Errors.Add(File+TEXT(": invalid_json")); continue; }
        double Version=0;
        if (!D->HasTypedField<EJson::Number>(TEXT("version")) || !D->TryGetNumberField(TEXT("version"),Version) || Version!=1)
        { Errors.Add(File+TEXT(": unsupported_version")); continue; }
        FCapability C;
        FString Why;
        C.Name=Field(D,TEXT("name"));
        C.Kind=Field(D,TEXT("kind"));
        C.Meaning=Field(D,TEXT("meaning"));
        C.Mapping=Field(D,TEXT("mapping"));
        auto Scope=Field(D,TEXT("scope")), Key=Field(D,TEXT("property")), Type=Field(D,TEXT("type"));
        FString Component=Field(D,TEXT("component"));
        if (C.Kind==TEXT("fact") && D->HasField(TEXT("tags")))
        {
            const FObject* Pairs=nullptr;
            TMap<FString,FString> Tags;
            if (Scope==TEXT("pawn") && Key.IsEmpty() && Type.IsEmpty() &&
                D->TryGetObjectField(TEXT("tags"),Pairs) && Pairs && *Pairs)
                for (const auto& Pair:(*Pairs)->Values)
                    Tags.Add(FString(FStringView(Pair.Key)),Pair.Value->Type==EJson::String?Pair.Value->AsString():FString());
            C=PawnTags(C.Name,C.Meaning,MoveTemp(Tags));
        }
        else if (C.Kind==TEXT("fact") && Schema::Identifier(Key) &&
            (Scope==TEXT("pawn") || Scope==TEXT("game_state") || Scope==TEXT("controller") ||
             Scope==TEXT("player_state") || (Scope==TEXT("pawn_component") && Schema::Identifier(Component))) &&
            (Type==TEXT("bool") || Type==TEXT("number")))
        {
            C.Fields=TEXT("value:")+Type;
            C.Binding=Scope+TEXT("/")+Component+TEXT("/")+Key;
            C.Query=[Scope,Key,Type,Component](UWorld& W,const FObject&)->FObject {
                UObject* O=PropertySubject(W,Scope,Component);
                if (!IsValid(O)) return {};
                auto* P=O->GetClass()->FindPropertyByName(*Key);
                if (!P || !P->HasAnyPropertyFlags(CPF_BlueprintVisible) || P->ArrayDim!=1) return {};
                auto R=MakeShared<FJsonObject>();
                if (Type==TEXT("bool"))
                {
                    auto* B=CastField<FBoolProperty>(P);
                    if (!B) return {};
                    R->SetBoolField(TEXT("value"),B->GetPropertyValue_InContainer(O));
                }
                else
                {
                    auto* N=CastField<FNumericProperty>(P);
                    if (!N) return {};
                    auto* V=N->ContainerPtrToValuePtr<void>(O);
                    R->SetNumberField(TEXT("value"),N->IsFloatingPoint()?N->GetFloatingPointPropertyValue(V):N->GetSignedIntPropertyValue(V));
                }
                return R;
            };
        }
        else if (C.Kind==TEXT("fact"))
            Why=TEXT("a fact needs a property, the type bool or number, and the scope pawn, game_state, controller, player_state or pawn_component with a component");
        if (Why.IsEmpty()) Why=Problem(C);
        if (Why.IsEmpty()) Files.Add(Admit(MoveTemp(C)));
        else
        {
            Errors.Add(File+TEXT(": invalid_binding: ")+Why);
            UE_LOG(LogTemp,Warning,TEXT("PawnWire refused .pawnwire/adapters/%s: %s"),*File,*Why);
        }
    }
}

void FAdapters::Reset()
{
    Subscriptions.Reset();
    if (UObjectInitialized()) for (auto& P:Cleanup) if (P.Value) P.Value();
    Cleanup.Reset();
    State.Reset();
    Last.Reset();
    Events.Reset();
    Armed=Recording=Lost=false;
    World.Reset();
}

void FAdapters::Stop()
{
    Reset();
    ActiveAdapters=nullptr;
    for (auto Token:Files) UnregisterCapability(Token);
    Files.Reset();
}

void FAdapters::Sync(UWorld* W,const FString& Id,const FString& Binding,FObservationSink& Rec,bool Run)
{
    if (Registry.IsEmpty() && !Armed && !Recording) { Revision=RevisionCounter; return; }
    const bool Capture=Rec.Retains(TEXT("adapters")) && W;
    if (W!=World.Get() || World.IsStale() || Binding!=Target || Revision!=RevisionCounter ||
        (!Run && !Capture && (Recording || Armed))) Reset();
    Revision=RevisionCounter;
    Target=Binding;
    World=W;
    Generation=Id;
    Recorder=&Rec;
    const bool Changed=Run!=Armed;
    if (Changed) { Events.Reset(); Lost=false; Armed=Run; }
    const bool NewClip=CaptureEpoch!=Rec.CaptureEpoch;
    CaptureEpoch=Rec.CaptureEpoch;
    if (Capture==Recording && !Changed && !NewClip) return;
    if (!Capture)
    {
        // Preserve the active live batch. Invalidate detached callbacks before cleanup.
        for (auto It=Cleanup.CreateIterator(); It; ++It)
        {
            if (Run && Requested.Contains(It.Key())) continue;
            Subscriptions.Remove(It.Key());
            Last.Remove(It.Key());
            State.Remove(It.Key());
            auto Detach=MoveTemp(It.Value());
            It.RemoveCurrent();
            if (Detach) Detach();
        }
    }
    if (Capture && (!Recording || NewClip))
    {
        for (const auto& P:State)
        {
            auto E=Rec.Make(TEXT("adapters"),TEXT("baseline"),TEXT("adapter"));
            E.Detail=P.Value;
            Rec.Add(MoveTemp(E));
        }
    }
    Recording=Capture;
    if (!W || (!Run && !Capture)) return;
    for (auto& Pair:Registry)
    {
        auto& C=Pair.Value;
        if ((!Capture && !Requested.Contains(C.Name)) || !C.Subscribe || !ResolveCapability(C.Name) || Cleanup.Contains(C.Name)) continue;
        Subscriptions.Add(C.Name,++Epoch);
        auto Off=C.Subscribe(*W,[this,IdName=C.Name,Stamp=Epoch](FObject Data){
            if (IsInGameThread() && ActiveAdapters==this && Subscriptions.FindRef(IdName)==Stamp && World.IsValid() &&
                ((Recording && Recorder->Retains(TEXT("adapters"))) || (Armed && Requested.Contains(IdName))))
                Publish(IdName,Data);
        });
        Cleanup.Add(C.Name,MoveTemp(Off));
        if (C.Query && !State.Contains(C.Name) && Cleanup[C.Name])
        {
            Limits();
            if (++Calls<=8)
                if (auto Result=C.Query(*W,MakeShared<FJsonObject>())) Publish(C.Name,Result,false,{},true);
        }
    }
}

void FAdapters::Limits()
{
    if (Frame!=GFrameCounter) { Frame=GFrameCounter; Calls=Published=0; }
}

void FAdapters::Publish(const FString& Name,FObject Data,bool Sample,FObject Arguments,bool Baseline)
{
    Limits();
    auto* C=ResolveCapability(Name);
    FString Encoded;
    if (++Published>64 || !C || !Data || !Schema::Matches(C->Fields,Data) ||
        !FJsonSerializer::Serialize(Data.ToSharedRef(),TJsonWriterFactory<>::Create(&Encoded)) ||
        FTCHARToUTF8(*Encoded).Length()>1024)
    {
        Lost=true;
        Last.Remove(Name);
        State.Remove(Name);
        if (Recording) Recorder->Drop(TEXT("adapters"));
        return;
    }
    FObject Copy;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Encoded),Copy)) return;
    auto R=MakeShared<FJsonObject>();
    R->SetStringField(TEXT("name"),Name);
    R->SetStringField(TEXT("world"),Generation);
    R->SetStringField(TEXT("role"),TEXT("standalone"));
    R->SetStringField(TEXT("schema"),C->Fields);
    R->SetStringField(TEXT("meaning"),C->Meaning);
    R->SetNumberField(TEXT("version"),C->Version);
    R->SetNumberField(TEXT("seq"),++Sequence);
    R->SetNumberField(TEXT("tick"),Tick);
    if (Baseline) R->SetBoolField(TEXT("baseline"),true);
    R->SetNumberField(TEXT("sim_s"),World->GetTimeSeconds());
    R->SetObjectField(TEXT("fields"),Copy);
    if (Arguments) R->SetObjectField(TEXT("args"),Arguments);
    if (!Sample && C->Kind==TEXT("fact"))
    {
        if (Last.FindRef(Name)==Encoded) return;
        Last.Add(Name,Encoded);
        State.Add(Name,R);
    }
    if (!Sample && !Baseline && Armed && Requested.Contains(Name))
    {
        if (Events.Num()<128) Events.Add(R);
        else Lost=true;
    }
    if (Recording)
    {
        auto E=Recorder->Make(TEXT("adapters"),Sample?TEXT("probe"):*C->Kind,TEXT("adapter"));
        E.Tick=Tick;
        E.Detail=R;
        if (Recorder->Add(MoveTemp(E))==INDEX_NONE) Last.Remove(Name);
    }
}

}
