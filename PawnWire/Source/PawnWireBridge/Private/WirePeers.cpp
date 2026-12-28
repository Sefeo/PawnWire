// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WirePeers.h"
#include "WireObservation.h"
#include "LiveAdapters.h"
#include "Engine/Console.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/GameViewportClient.h"
#include "Engine/NetConnection.h"
#include "Engine/PackageMapClient.h"
#include "GameFramework/PlayerState.h"
#include "GameFramework/GameStateBase.h"
#include "Serialization/JsonSerializer.h"
#include "UnrealClient.h"
#include "EngineUtils.h"

namespace PawnWire
{
namespace
{
bool Integer(const FObject& Q,const TCHAR* Key,int32 Min,int32 Max,int32& V)
{
    double D;
    if(!Q || !Q->HasTypedField<EJson::Number>(Key) || !Q->TryGetNumberField(Key,D) ||
        !FMath::IsFinite(D) || D<Min || D>Max || D!=int32(D)) return false;
    V=int32(D);
    return true;
}
}

#include "PeerInput.inl"

static bool Console(const FRoster::FNode& N)
{
    auto* V=N.World.IsValid() ? N.World->GetGameViewport() : nullptr;
    return V && V->ViewportConsole && V->ViewportConsole->ConsoleActive();
}

FString FPeers::Blocked(bool Running)
{
    if(SeparateProcess && SeparateProcess()) return TEXT("separate_process");
    auto* S=Find(TEXT("@s"));
    if(!S || !S->Driver.IsValid() || !S->World.IsValid()) return TEXT("no_server");
    for(const auto& C:S->Driver->ClientConnections)
    {
        if(!C) continue;
        const auto Address=C->LowLevelGetRemoteAddress(false);
        if(Address!=TEXT("127.0.0.1") && Address!=TEXT("::1") && Address!=TEXT("[::1]")) return TEXT("remote_client");
    }
    int32 Players=0;
    for(const auto& N:Nodes) if(!N.Seat.IsEmpty()) ++Players;
    if(!Running && Players>4) return TEXT("too_many_players");
    if(S->World->IsPaused()) return TEXT("paused");
    return {};
}

FString FPeers::Reason(FNode& N)
{
    if(!N.World.IsValid() || !N.Driver.IsValid()) return TEXT("joining");
    if(auto* GI=N.World->GetGameInstance(); GI && GI->GetNumLocalPlayers()>1) return TEXT("split_screen");
    if(!N.Controller.IsValid() || !N.Raw.IsValid()) return TEXT("joining");
    if(!N.Pawn.IsValid() || !N.Pawn->IsLocallyControlled()) return TEXT("no_pawn");
    if(!N.Pawn->GetIsReplicated()) return TEXT("pawn_not_replicated");
    if(N.World->IsPaused()) return TEXT("paused");
    if(Console(N)) return TEXT("console_open");
    auto* S=Find(TEXT("@s"));
    if(!S || !Resolve(*S,N)) return TEXT("identity_pending");
    return {};
}

bool FPeers::Joining()
{
    auto* S=Find(TEXT("@s"));
    if(!S || !S->Driver.IsValid()) return false;
    int32 Clients=0;
    for(const auto& N:Nodes) if(!N.Server) ++Clients;
    return S->Driver->ClientConnections.Num()!=Clients;
}

// Every seat ready. A plan needs only the seats it drives.
bool FPeers::Ready()
{
    if(!Blocked(false).IsEmpty() || Joining()) return false;
    bool Any=false;
    for(auto& N:Nodes)
    {
        if(N.Seat.IsEmpty()) continue;
        Any=true;
        if(!Reason(N).IsEmpty()) return false;
    }
    return Any;
}

FObject FPeers::Snapshot(FNode& View,FNode& Owner)
{
    auto* P=Resolve(View,Owner);
    auto Row=Status(P ? TEXT("ok") : TEXT("pending"));
    Row->SetStringField(TEXT("WorldId"),View.Id);
    Row->SetNumberField(TEXT("PIEInstance"),View.Instance);
    Row->SetStringField(TEXT("peer"),View.Server ? TEXT("@s") : View.Seat);
    Row->SetStringField(TEXT("owner"),Owner.Seat);
    Row->SetStringField(TEXT("NetRole"),Role(P));
    Row->SetNumberField(TEXT("tick"),View.Tick);
    Row->SetNumberField(TEXT("host_us"),FMath::FloorToDouble(HostMs()*1000));
    if(P)
    {
        Row->SetStringField(TEXT("NetGUID"),GuidOf(View.Driver.Get(),P));
        FSample::Vector(Row,TEXT("pos"),P->GetActorLocation());
        FSample::Vector(Row,TEXT("velocity"),P->GetVelocity());
    }
    else
    {
        const FString Why=Reason(Owner);
        Row->SetStringField(TEXT("reason"),Why.IsEmpty() ? FString(TEXT("identity_pending")) : Why);
    }
    return Row;
}

FObject FPeers::Describe(bool Drive,bool Setup)
{
    auto R=Status(TEXT("ok"));
    R->SetBoolField(TEXT("multiplayer_pie"),true);
    R->SetBoolField(TEXT("peer_trials"),true);
    R->SetBoolField(TEXT("peer_timed_actions"),true);
    R->SetBoolField(TEXT("drive"),Drive);
    R->SetBoolField(TEXT("setup"),Setup);
    const FString Global=Blocked(false);
    const bool All=Ready();
    R->SetBoolField(TEXT("ready"),All);
    if(!All) R->SetStringField(TEXT("reason"),!Global.IsEmpty() ? Global : Joining() ? TEXT("joining") : TEXT("seat_not_ready"));
    R->SetStringField(TEXT("target"),Target);
    auto* Server=Find(TEXT("@s"));
    if(Server && Server->CleanupFailed) R->SetBoolField(TEXT("modified"),true);
    R->SetStringField(TEXT("server"),!Server ? TEXT("pending") : Server->Seat.IsEmpty()?TEXT("dedicated"):TEXT("listen"));
    R->SetObjectField(TEXT("network"),Network());
    FValues Rows;
    for(auto& N:Nodes)
    {
        auto Row=Snapshot(N,N);
        Row->SetStringField(TEXT("seat"),N.Seat);
        const FString Why=!Global.IsEmpty() || N.Seat.IsEmpty() ? Global : Reason(N);
        Row->SetBoolField(TEXT("ready"),Why.IsEmpty());
        if(Why.IsEmpty()) Row->RemoveField(TEXT("reason"));
        else Row->SetStringField(TEXT("reason"),Why);
        Row->SetBoolField(TEXT("player_input"),N.Raw.IsValid());
        Row->SetBoolField(TEXT("enhanced_input"),N.Inputs.Owner.IsValid());
        Row->SetStringField(TEXT("transport"),N.Server ? (N.Seat.IsEmpty()?TEXT("server"):TEXT("local")):TEXT("UNetConnection"));
        Row->SetNumberField(TEXT("gap_ms"),N.Gap);
        FValues Actions;
        for(auto& A:N.Inputs.Actions) if(A.Asset.IsValid() && Actions.Num()<64)
            Actions.Add(MakeShared<FJsonValueObject>(A.Describe()));
        Row->SetArrayField(TEXT("actions"),Actions);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("peers"),Rows);
    return R;
}

#if DO_ENABLE_NET_TEST
static bool SameSettings(const FPacketSimulationSettings& A,const FPacketSimulationSettings& B)
{
    return FPacketSimulationSettings::StaticStruct()->CompareScriptStruct(&A,&B,0);
}
static bool ConnectionsMatch(UNetDriver* Driver,const FPacketSimulationSettings& Expected)
{
    if(Driver->ServerConnection && !SameSettings(Driver->ServerConnection->PacketSimulationSettings,Expected)) return false;
    for(const auto& C:Driver->ClientConnections) if(!C || !SameSettings(C->PacketSimulationSettings,Expected)) return false;
    return true;
}
#endif

#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
FObject FPeers::TestLagConflict(bool Edit)
{
#if DO_ENABLE_NET_TEST
    auto* Node=Find(TEXT("@c2"));
    auto* D=Node ? Node->Driver.Get() : nullptr;
    if(!D || !D->ServerConnection) return Status(TEXT("no_connection"));
    auto& Settings=D->ServerConnection->PacketSimulationSettings;
    if(Edit)
    {
        if(!Active || Restore.Num()!=1 || Restore[0].Driver!=D || Restore[0].Applied.PktLag!=80 ||
           !ConnectionsMatch(D,Restore[0].Applied)) return Status(TEXT("unexpected_profile"));
        TestConflict=Restore[0];
        Settings.PktLag=37;
    }
    else
    {
        if(Active || !TestConflict || TestConflict->Driver!=D || Settings.PktLag!=37 ||
           !SameSettings(D->PacketSimulationSettings,TestConflict->Applied)) return Status(TEXT("edit_lost"));
        D->PacketSimulationSettings=TestConflict->Previous;
        D->OnPacketSimulationSettingsChanged();
        TestConflict.Reset();
    }
    auto R=Status(TEXT("ok"));
    R->SetNumberField(TEXT("connection_lag"),Settings.PktLag);
    return R;
#else
    return Status(TEXT("unsupported_driver"));
#endif
}
#endif

FString FPeers::Configure(const FObject& Q,bool Allowed)
{
    if(!Q->HasField(TEXT("setup"))) return {};
    if(!Allowed) return TEXT("setup_disabled");
#if DO_ENABLE_NET_TEST
    // One profile, or a list with one profile for each sender. All are judged before any driver is changed.
    const auto Given=Q->TryGetField(TEXT("setup"));
    const FValues Rows=Given->Type==EJson::Array ? Given->AsArray() : FValues{Given};
    if(Rows.IsEmpty() || Rows.Num()>Nodes.Num()) return TEXT("invalid_profile");
    TArray<FRestore> Wanted;
    for(const auto& Row:Rows)
    {
        const FObject* Options=nullptr;
        const FObject* Out=nullptr;
        if(!Row->TryGetObject(Options) || !(*Options)->TryGetObjectField(TEXT("outbound"),Out) ||
            (*Out)->Values.Num()!=4) return TEXT("invalid_profile");
        const FString Peer=Field(*Options,TEXT("peer"));
        auto* N=Find(Peer);
        if(!N || (N->Server && Peer!=TEXT("@s"))) return TEXT("invalid_sender");
        auto* D=N->Driver.Get();
        if(!D || D->bNeverApplyNetworkEmulationSettings) return TEXT("unsupported_driver");
        if(Wanted.ContainsByPredicate([D](const FRestore& Other){return Other.Driver==D;})) return TEXT("duplicate_sender");
        auto P=D->PacketSimulationSettings;
        if(P.PktFrameDelay || P.PktLagMin || P.PktLagMax || P.PktLagVariance || P.PktJitter || P.PktBufferBloatInMS)
            return TEXT("profile_conflict");
        bool OrderPackets=false;
        if(!Integer(*Out,TEXT("NetPktLag"),0,2000,P.PktLag) || !Integer(*Out,TEXT("NetPktLoss"),0,100,P.PktLoss) ||
            !Integer(*Out,TEXT("NetPktDup"),0,100,P.PktDup) || !(*Out)->HasTypedField<EJson::Boolean>(TEXT("NetPktOrder")) ||
            !(*Out)->TryGetBoolField(TEXT("NetPktOrder"),OrderPackets) ||
            (int(P.PktLag>0)+int(P.PktDup>0)+int(OrderPackets)>1)) return TEXT("invalid_profile");
        P.PktOrder=OrderPackets;
        if(!ConnectionsMatch(D,D->PacketSimulationSettings)) return TEXT("connection_override");
        Wanted.Add(FRestore{D,D->PacketSimulationSettings,P});
    }
    for(const auto& Change:Wanted)
    {
        auto* D=Change.Driver.Get();
        Restore.Add(Change);
        // Avoid SetPacketSimulationSettings which permanently changes bForcedPacketSettings.
        D->PacketSimulationSettings=Change.Applied;
        D->OnPacketSimulationSettingsChanged();
        if(!ConnectionsMatch(D,Change.Applied)) return TEXT("readback_failed");
    }
    Result->SetField(TEXT("setup"),Given);
    if(Capture && Capture->Enabled()) Capture->RecordFixture(Network());
    return {};
#else
    return TEXT("unsupported_driver");
#endif
}

FString FPeers::Signature(const FNode& N,const FLane& L) const
{
    TArray<FString> Parts;
    for(const auto& M:N.Inputs.Entries)
    {
        if(!L.Routed) { if(M.Asset==L.Action) Parts.AddUnique(M.Key.ToString()); }
        else if(!L.Wait && L.Uses(M.Key)) Parts.AddUnique(GetNameSafe(M.Asset.Get())+TEXT(":")+M.Key.ToString());
    }
    Parts.Sort();
    return FString::Join(Parts,TEXT(","));
}

FPeers::FDriven* FPeers::DrivenSeat(const FString& Seat)
{
    return Driven.FindByPredicate([&](const FDriven& D){return D.Seat==Seat;});
}

// The step that was sending input ends here. A wait is not input, so it carries on.
void FPeers::CutStep(const FString& Seat,const FString& Why)
{
    for(auto& L:Lanes)
    {
        if(L.Seat!=Seat || !L.Left) continue;
        if(L.Wait || !L.Started) return;
        L.Release();
        L.Left=0;
        L.Injected=false;
        L.Receipt->SetStringField(TEXT("cut"),Why);
        return;
    }
}

// Releases the seat's input once and ends its lanes. Other seats carry on.
void FPeers::EndSeat(const FString& Seat,const FString& Why)
{
    for(auto& L:Lanes)
    {
        if(L.Seat!=Seat || !L.Left) continue;
        L.Release();
        L.Left=0;
        L.Injected=false;
        L.Receipt->SetStringField(TEXT("stopped"),Why);
        if(!L.Started) L.Receipt->SetBoolField(TEXT("sent"),false);
    }
}

void FPeers::Check()
{
    for(const auto& Peer:Observed) if(!Find(Peer)) Lost=true;
    for(auto& D:Driven)
    {
        const auto Pending=[&](const FLane& L){return L.Seat==D.Seat && L.Left;};
        if(!Lanes.ContainsByPredicate(Pending)) continue;
        auto* N=Find(D.Seat);
        if(!N || !N->World.IsValid()) { EndSeat(D.Seat,TEXT("player_left")); continue; }
        if(Console(*N)) { EndSeat(D.Seat,TEXT("console_open")); continue; }
        APawn* Current=N->Controller.IsValid() ? N->Controller->GetPawn() : nullptr;
        FString Changed;
        if(N->Controller!=D.Controller || !D.Pawn.IsValid() || Current!=D.Pawn.Get())
        {
            // Old input never reaches a new pawn unless the lane asked for it.
            if(!D.Follow) { EndSeat(D.Seat,TEXT("pawn_gone")); continue; }
            if(!D.Away)
            {
                D.Away=true;
                CutStep(D.Seat,TEXT("pawn_gone"));
                for(auto& L:Lanes) if(Pending(L) && !L.Wait && !L.Started) L.Deferred=true;
                continue;
            }
            // The new pawn is taken up once the server can match it and the lanes' mappings are back.
            if(!Current || N->Pawn.Get()!=Current || !Reason(*N).IsEmpty()) continue;
            bool Mapped=true;
            for(const auto& L:Lanes)
            {
                if(!Pending(L) || L.Mapping.IsEmpty()) continue;
                const FString Now=Signature(*N,L);
                if(Now.IsEmpty()) Mapped=false;
                else if(Now!=L.Mapping) Changed=TEXT("mapping_changed");
            }
            if(!Changed.IsEmpty()) { EndSeat(D.Seat,Changed); continue; }
            if(!Mapped) continue;
            D.Pawn=Current;
            D.Controller=N->Controller;
            D.Away=false;
            for(auto& L:Lanes) if(Pending(L) && L.Routed) { L.Raw=N->Raw; L.View=N->World->GetGameViewport(); }
            continue;
        }
        for(const auto& L:Lanes)
        {
            if(!Pending(L) || L.Mapping.IsEmpty()) continue;
            const FString Now=Signature(*N,L);
            // A following lane outlasts a mapping that is taken away, as games do at death.
            if(Now==L.Mapping || (D.Follow && Now.IsEmpty())) continue;
            Changed=TEXT("mapping_changed");
        }
        if(!Changed.IsEmpty()) EndSeat(D.Seat,Changed);
    }
}

FValues FPeers::TraceRows(const FTraceData& Data,int32 From,int32 Count)
{
    FValues Out;
    const int32 Tracks=Data.Tracks.Num();
    for(int32 I=From; I<Data.Ms.Num() && I<From+Count; ++I)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetNumberField(TEXT("ms"),Data.Ms[I]);
        for(int32 T=0; T<Tracks; ++T)
        {
            if(!Data.Have[I*Tracks+T]) continue;
            FSample::Vector(Row,*(Data.Tracks[T].View+TEXT("/")+Data.Tracks[T].Owner),Data.At[I*Tracks+T]);
        }
        Out.Add(MakeShared<FJsonValueObject>(Row));
    }
    return Out;
}

// Puts the positions into the receipt, or keeps them to be read in parts when they would not fit a reply.
void FPeers::KeepTrace()
{
    auto Spans=MakeShared<FJsonObject>();
    for(const auto& T:Paths->Tracks)
    {
        FValues Rows;
        for(const auto& S:T.Spans)
        {
            auto Row=MakeShared<FJsonObject>();
            Row->SetNumberField(TEXT("from_ms"),S.From);
            Row->SetStringField(TEXT("pawn"),S.Pawn);
            if(S.Gone>=0)
            {
                Row->SetNumberField(TEXT("gone_ms"),S.Gone);
                FSample::Vector(Row,TEXT("last_pos"),S.Last);
            }
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        Spans->SetArrayField(T.View+TEXT("/")+T.Owner,Rows);
    }
    Result->SetObjectField(TEXT("tracks"),Spans);
    Result->SetNumberField(TEXT("trace_rows"),Paths->Ms.Num());
    if(int64(Paths->Ms.Num())*TraceRowBytes(*Paths)<=12000)
        Result->SetArrayField(TEXT("trace"),TraceRows(*Paths,0,Paths->Ms.Num()));
    else
    {
        Result->SetBoolField(TEXT("trace_paged"),true);
        if(KeptOrder.Num()>=2) { KeptPaths.Remove(KeptOrder[0]); KeptOrder.RemoveAt(0); }
        KeptOrder.Add(Id);
        KeptPaths.Add(Id,Paths);
    }
    Paths.Reset();
}

void FPeers::Stop(const FString& Reason)
{
    if(!Active) return;
    Active=false;
    Trial=false;
    PendingViews.Reset();
    for(auto& Off:Detach) Off();
    Detach.Reset();
    Result->SetArrayField(TEXT("events"),Events);
    Result->SetBoolField(TEXT("event_gap"),Lost);
    Events.Reset();
    Observed.Reset();
    Lost=false;
    bool Clean=true;
    for(auto& L:Lanes)
    {
        if(L.Down && !L.Release()) Clean=false;
        if(const auto* D=DrivenSeat(L.Seat); D && D->Away && L.Left) L.Receipt->SetStringField(TEXT("waiting"),TEXT("new_pawn"));
    }
    const bool Released=Clean;
    Result->SetBoolField(TEXT("input_released"),Released);
#if DO_ENABLE_NET_TEST
    for(auto& Saved:Restore)
    {
        auto* D=Saved.Driver.Get();
        if(!D) continue;    // The sender left and took its settings with it.
        if(!SameSettings(D->PacketSimulationSettings,Saved.Applied) ||
           !ConnectionsMatch(D,Saved.Applied)) {Clean=false;continue;}
        D->PacketSimulationSettings=Saved.Previous;
        D->OnPacketSimulationSettingsChanged();
        if(!SameSettings(D->PacketSimulationSettings,Saved.Previous) ||
           !ConnectionsMatch(D,Saved.Previous)) Clean=false;
    }
    if(!Restore.IsEmpty())
    {
        Restore.Reset();
        Result->SetObjectField(TEXT("restored"),Network());
        if(Capture && Capture->Enabled()) Capture->RecordFixture(Network());
    }
#endif
    // InjectInputForAction is frame-local. No global flush or synthetic releases.
    if(Passive) Result->SetArrayField(TEXT("trace"),Trace);
    else if(Paths) KeepTrace();
    if(!Sampled.IsEmpty())
    {
        // A check needs to know how long the values were watched.
        Result->SetNumberField(TEXT("ran_ms"),Start ? HostMs()-Start : 0);
        ReportState(Sampled,Result);
    }
    if(Comparing && ErrorHistory)
    {
        // A dropped server call is evidence even when it happened before the comparison.
        if(const FValues Calls=ErrorHistory->DroppedCalls(); Calls.Num())
        {
            Result->SetArrayField(TEXT("dropped_calls"),Calls);
            NameDropped(Result);
        }
    }
    // Iris drops such a call with a Verbose line only, so an empty list would mean nothing.
    if(const auto* Server=Find(TEXT("@s")); (Comparing || !Passive) && Server && Server->Driver.IsValid() &&
        Server->Driver->IsUsingIrisReplication())
        Result->SetStringField(TEXT("dropped_calls_unavailable"),TEXT("iris"));
    Sampled.Reset();
    PointCount=0;
    Comparing=false;
    Passive=false;
    Scanned.Reset();
    Bound=false;
    Trace.Reset();
    Lanes.Reset();
    Driven.Reset();
    Result->SetStringField(TEXT("status"),Clean ? Reason : (Released ? TEXT("restore_failed") : TEXT("release_unavailable")));
    Result->SetBoolField(TEXT("cleanup"),Clean);
    // A later connection cannot certify the state left by failed cleanup.
    if(!Clean)
    {
        if(auto* Server=Find(TEXT("@s"))) Server->CleanupFailed=true;
        Result->SetBoolField(TEXT("modified"),true);
    }
    if(Diagnostics)
    {
        Diagnostics->Finish(Result);
        Diagnostics.Reset();
        const FObject* Found=nullptr;
        if(Result->TryGetObjectField(TEXT("diagnostics"),Found)) NameDropped(*Found);
    }
    Results.Add(Id,Result);
}

FObject FPeers::Request(const FObject& Q,bool Drive,bool Setup)
{
    const FString Op=Field(Q,TEXT("op"));
    if(Op==TEXT("describe")) return Describe(Drive,Setup);
    if(Op==TEXT("adapter") && Field(Q,TEXT("mode"))==TEXT("read"))
    {
        auto* View=Find(Field(Q,TEXT("peer")));
        if(!View || !View->World.IsValid()) return Status(TEXT("peer_required"));
        auto Row=FLiveAdapters::ReadPeer(*View->World.Get(),Q);
        Row->SetStringField(TEXT("WorldId"),View->Id);
        Row->SetNumberField(TEXT("PIEInstance"),View->Instance);
        Row->SetNumberField(TEXT("tick"),View->Tick);
        Row->SetNumberField(TEXT("host_us"),HostMs()*1000);
        return Row;
    }
    if(Op==TEXT("read") && Field(Q,TEXT("query"))==TEXT("peer_state"))
    {
        if(const FString Why=Blocked(true); Why==TEXT("no_server") || Why==TEXT("separate_process"))
        {
            auto R=Status(TEXT("not_ready"));
            R->SetStringField(TEXT("reason"),Why);
            return R;
        }
        return ReadState(Q);
    }
    // state, inspect, nearby and the other queries read the one player of a standalone world.
    if(Op==TEXT("read") && !Field(Q,TEXT("query")).IsEmpty()) return Status(TEXT("single_player_only"));
    if(Op==TEXT("read"))
    {
        auto* N=Find(Field(Q,TEXT("peer")));
        auto* Owner=Find(Field(Q,TEXT("owner")));
        if(!N || !Owner || Owner->Seat.IsEmpty()) return Status(TEXT("peer_required"));
        return Snapshot(*N,*Owner);
    }
    if(Op==TEXT("trace"))
    {
        const auto* Data=KeptPaths.Find(Field(Q,TEXT("id")));
        int32 From;
        if(!Data || !Integer(Q,TEXT("from"),0,(*Data)->Ms.Num(),From)) return Status(TEXT("unknown_trace"));
        const int32 Count=FMath::Max(1,32000/TraceRowBytes(**Data));
        auto R=Status(TEXT("ok"));
        R->SetArrayField(TEXT("rows"),TraceRows(**Data,From,Count));
        if(From+Count<(*Data)->Ms.Num()) R->SetNumberField(TEXT("next"),From+Count);
        return R;
    }
    const FString Key=Field(Q,TEXT("id"));
    if(Op==TEXT("collect") || Op==TEXT("control"))
    {
        if(Active && Id==Key)
        {
            if(Op==TEXT("collect")) return Status(TEXT("running"));
            if(Field(Q,TEXT("command"))!=TEXT("cancel")) return Status(TEXT("unknown_control"));
            Stop(TEXT("cancelled"));
        }
        return Results.Contains(Key) ? Results[Key] : Status(TEXT("unknown_run"));
    }
    const bool Scan=Field(Q,TEXT("test"))==TEXT("peer_motion");
    const bool Compare=Field(Q,TEXT("test"))==TEXT("peer_compare");
    if(Op!=TEXT("submit") || (!Scan && !Compare && Field(Q,TEXT("test"))!=TEXT("parallel")))
        return Status(TEXT("single_player_only"));
    FGuid G;
    if(Key.Len()!=32 || !FGuid::ParseExact(Key,EGuidFormats::Digits,G)) return Status(TEXT("invalid_id"));
    FString Encoded;
    FJsonSerializer::Serialize(Q.ToSharedRef(),TJsonWriterFactory<>::Create(&Encoded));
    if(Requests.Contains(Key))
    {
        if(Requests[Key]!=Encoded) return Status(TEXT("id_conflict"));
        return Results.Contains(Key) ? Results[Key] : Status(TEXT("running"));
    }
    if(Retired.Contains(Key)) return Status(TEXT("id_expired"));
    if(!Drive && !Scan && !Compare) return Status(TEXT("drive_disabled"));
    if(Active) return Status(TEXT("busy"));
    // A comparison only reads, so a pause or an unready seat does not stop it.
    FString Unready=Scan ? FString() : Blocked(Compare);
    if(Compare && Unready!=TEXT("no_server") && Unready!=TEXT("separate_process")) Unready.Reset();
    if(const FString Why=Unready; !Why.IsEmpty())
    {
        auto R=Status(TEXT("not_ready"));
        R->SetStringField(TEXT("reason"),Why);
        return R;
    }
    if(Compare)
    {
        int32 Duration;
        if(!Integer(Q,TEXT("duration_ms"),0,10000,Duration)) return Status(TEXT("invalid_compare"));
        auto Help=MakeShared<FJsonObject>();
        TArray<FSeries> Wanted;
        if(const FString Why=ReadPaths(Q,Wanted,Help); !Why.IsEmpty())
        {
            auto R=Status(Why);
            for(const auto& Pair:Help->Values) R->Values.Add(Pair.Key,Pair.Value);
            return R;
        }
        if(Wanted.IsEmpty()) return Status(TEXT("invalid_compare"));
        if(Order.Num()>=16) {Retired.Add(Order[0]);Results.Remove(Order[0]);Requests.Remove(Order[0]);Order.RemoveAt(0);}
        Order.Add(Key);
        Requests.Add(Key,Encoded);
        Id=Key;
        Result=Status(TEXT("running"));
        Result->SetStringField(TEXT("id"),Id);
        Result->SetObjectField(TEXT("network"),Network());
        Result->SetStringField(TEXT("server"),Find(TEXT("@s"))->Seat.IsEmpty()?TEXT("dedicated"):TEXT("listen"));
        Paths.Reset();
        Trace.Reset();
        Sampled=MoveTemp(Wanted);
        PointCount=0;
        for(auto& S:Sampled) Look(S,0);
        Start=HostMs();
        Deadline=Start+Duration+1000;
        Tail=Duration;
        Comparing=Active=true;
        if(!Duration) Stop(TEXT("completed"));
        return Duration ? Status(TEXT("running")) : Results[Key];
    }
    // Only a change to a player this plan drives makes an earlier description stale.
    const FString Asked=Field(Q,TEXT("target"));
    const auto* Known=Targets.FindByPredicate([&](const auto& Row){return Row.Key==Asked;});
    if(!Known) return Status(TEXT("target_changed"));
    const int32 Described=Known->Value;
    if(Scan)
    {
        ScanView=Field(Q,TEXT("peer"));
        ScanOwner=Field(Q,TEXT("owner"));
        ScanClass=Field(Q,TEXT("class"));
        int32 Duration;
        if(!Find(ScanView) || Q->HasField(TEXT("setup")) || ScanClass.Len()>100 ||
            (ScanClass.IsEmpty() ? !Find(ScanOwner) || ScanOwner==TEXT("@s") : !ScanOwner.IsEmpty()) ||
            !Integer(Q,TEXT("duration_ms"),50,3000,Duration)) return Status(TEXT("invalid_scan"));
        if(Order.Num()>=16) {Retired.Add(Order[0]);Results.Remove(Order[0]);Requests.Remove(Order[0]);Order.RemoveAt(0);}
        Order.Add(Key);
        Requests.Add(Key,Encoded);
        Id=Key;
        Result=Status(TEXT("running"));
        Result->SetStringField(TEXT("id"),Id);
        Result->SetObjectField(TEXT("network"),Network());
        Trace.Reset();
        Paths.Reset();
        Start=HostMs();
        Deadline=Start+Duration+1000;
        Tail=Duration;
        LastScan=0;
        Passive=Active=true;
        return Status(TEXT("running"));
    }
    const FValues* Steps=nullptr;
    bool Strict=false;
    if(Q->HasField(TEXT("trial")) && (!Q->TryGetBoolField(TEXT("trial"),Strict) ||
        Q->HasField(TEXT("setup")) || Q->HasField(TEXT("events")))) return Status(TEXT("invalid_trial"));
    int32 TimeoutMs,ObserveMs,MaxSkew,MaxLate;
    if(!Q->TryGetArrayField(TEXT("lanes"),Steps) || Steps->IsEmpty() || Steps->Num()>32 ||
        !Integer(Q,TEXT("timeout_ms"),100,30000,TimeoutMs) || !Integer(Q,TEXT("observe_ms"),0,30000,ObserveMs) ||
        !Integer(Q,TEXT("max_skew_ms"),0,1000,MaxSkew) || !Integer(Q,TEXT("max_late_ms"),0,1000,MaxLate))
        return Status(TEXT("invalid_plan"));
    TArray<FAllowedError> Allow;
    if(!ReadAllowedErrors(Q,Allow)) return Status(TEXT("invalid_allow_errors"));
    TArray<FLane> Pending;
    TArray<FDriven> Driving;
    int32 SeatsUsed=0;
    bool HasAction=false,HasRaw=false,HasWait=false;
    FValues Receipts;
    const auto Refuse=[](const FString& Why,const FObject& Help){
        auto R=Status(Why);
        for(const auto& Pair:Help->Values) R->Values.Add(Pair.Key,Pair.Value);
        return R;
    };
    auto Asking=MakeShared<FJsonObject>();
    TArray<FSeries> Requested;
    if(const FString Why=ReadPaths(Q,Requested,Asking); !Why.IsEmpty()) return Refuse(Why,Asking);
    for(auto& Item:*Steps)
    {
        if(Item->Type!=EJson::Object) return Status(TEXT("invalid_lane"));
        auto Step=Item->AsObject();
        auto Peer=Field(Step,TEXT("peer"));
        auto* N=Find(Peer);
        if(!N || N->Seat!=Peer) return Status(TEXT("invalid_owner"));
        int32 Index=0,Previous=INDEX_NONE,Count=0;
        if(Step->HasField(TEXT("index")) && !Integer(Step,TEXT("index"),0,7,Index)) return Status(TEXT("invalid_lane"));
        for(int32 I=0;I<Pending.Num();++I) if(Pending[I].Seat==Peer) {Previous=I;++Count;}
        if(Count!=Index || (!Index && ++SeatsUsed>4)) return Status(TEXT("invalid_owner"));
        if(!Index)
        {
            const FString Why=Reason(*N);
            if(!Why.IsEmpty() || N->Bound>Described)
            {
                auto R=Status(Why.IsEmpty() ? TEXT("target_changed") : TEXT("seat_not_ready"));
                R->SetStringField(TEXT("seat"),Peer);
                if(!Why.IsEmpty()) R->SetStringField(TEXT("reason"),Why);
                return R;
            }
            auto& Seat=Driving.AddDefaulted_GetRef();
            Seat.Seat=Peer;
            Seat.Pawn=N->Pawn;
            Seat.Controller=N->Controller;
            Step->TryGetBoolField(TEXT("follow"),Seat.Follow);
        }
        auto* Binding=N->Inputs.Actions.FindByPredicate([&](auto& A){return A.Handle==Field(Step,TEXT("action"));});
        const FValues* Values=nullptr;
        int32 OffsetMs;
        auto& Lane=Pending.AddDefaulted_GetRef();
        if(!Integer(Step,TEXT("offset_ms"),0,TimeoutMs,OffsetMs)) return Status(TEXT("invalid_lane"));
        if(Index && OffsetMs) return Status(TEXT("invalid_lane"));
        Lane.Previous=Previous;
        Lane.Seat=Peer;
        Lane.Offset=OffsetMs;
        Lane.Receipt=Snapshot(*N,*N);
        if(Step->HasField(TEXT("route")) ? Step->HasField(TEXT("hold_s")) : Step->HasField(TEXT("duration_ms")))
            return Status(TEXT("invalid_hold"));
        if(Field(Step,TEXT("route"))==TEXT("until"))
        {
            const FObject* Condition=nullptr;
            int32 Within=5000;
            if(Step->HasField(TEXT("action")) || Step->HasField(TEXT("key")) || Step->HasField(TEXT("segments")) ||
                !Step->TryGetObjectField(TEXT("state"),Condition) ||
                (Step->HasField(TEXT("within_ms")) && !Integer(Step,TEXT("within_ms"),1,10000,Within)))
                return Status(TEXT("invalid_wait"));
            auto Series=MakeShared<FSeries>();
            auto Help=MakeShared<FJsonObject>();
            Help->SetStringField(TEXT("path"),Field(*Condition,TEXT("path")));
            // A path without a machine is read on the lane's own.
            FString Why=ParsePath(Field(*Condition,TEXT("path")),Peer,Series->Path);
            if(Why.IsEmpty()) Why=Series->Condition.Expect(*Condition);
            if(Why.IsEmpty()) Why=Preflight(*Series,Help);
            if(!Why.IsEmpty()) return Refuse(Why,Help);
            Lane.Receipt->SetStringField(TEXT("route"),TEXT("until"));
            Lane.Receipt->SetStringField(TEXT("path"),Series->Path.Key);
            Lane.Until=Series;
            Lane.Within=Within;
            Lane.Routed=Lane.Wait=true;
            Lane.Left=1;
            HasWait=true;
        }
        else if(Step->HasField(TEXT("route")))
        {
            if(Step->HasField(TEXT("action")) || Step->HasField(TEXT("value"))) return Status(TEXT("input_conflict"));
            auto Error=Lane.Prepare(Step,*N);
            if(!Error.IsEmpty()) return Status(Error);
            HasRaw|=!Lane.Wait;
        }
        else
        {
            HasAction=true;
            if(!Binding || !Binding->Asset.IsValid() || !N->Inputs.Owner.IsValid() ||
                !Step->TryGetArrayField(TEXT("value"),Values) ||
                Values->Num()!=Binding->Components()) return Status(TEXT("invalid_action"));
            if(Step->HasField(TEXT("hold_s")))
            {
                if(Step->HasField(TEXT("ticks")) || !Step->HasTypedField<EJson::Number>(TEXT("hold_s")) ||
                    !Step->TryGetNumberField(TEXT("hold_s"),Lane.HoldSeconds) ||
                    !(Lane.HoldSeconds>=.01 && Lane.HoldSeconds<=5)) return Status(TEXT("invalid_hold"));
                Lane.Left=1;
                Lane.Receipt->SetNumberField(TEXT("requested_s"),Lane.HoldSeconds);
            }
            else if(!Integer(Step,TEXT("ticks"),1,600,Lane.Left)) return Status(TEXT("invalid_action"));
            Lane.Action=Binding->Asset;
            for(int32 I=0;I<Values->Num();++I)
            {
                auto& V=(*Values)[I];
                if(V->Type!=EJson::Number || !FMath::IsFinite(V->AsNumber()) || FMath::Abs(V->AsNumber())>1)
                    return Status(TEXT("invalid_value"));
                Lane.Value[I]=V->AsNumber();
            }
            if(Lane.Value.IsNearlyZero() || N->Inputs.Owner->GetActionValue(Lane.Action.Get()).IsNonZero())
                return Status(TEXT("input_conflict"));
            Lane.Receipt->SetStringField(TEXT("action"),Lane.Action->GetName());
            Lane.Receipt->SetStringField(TEXT("route"),TEXT("action"));
        }
        for(int32 I=0;I<Pending.Num()-1;++I)
        {
            const auto& Other=Pending[I];
            if(Other.Seat!=Peer || Other.Routed==Lane.Routed) continue;
            const auto& RawStep=Lane.Routed?Lane:Other;
            const auto& ActionStep=Lane.Routed?Other:Lane;
            for(const auto& Mapping:N->Inputs.Entries)
                if(Mapping.Asset==ActionStep.Action && RawStep.Uses(Mapping.Key)) return Status(TEXT("input_conflict"));
        }
        Lane.Mapping=Signature(*N,Lane);
        Lane.Receipt->SetNumberField(TEXT("index"),Index);
        Lane.Receipt->SetStringField(TEXT("peer"),Peer);
        Receipts.Add(MakeShared<FJsonValueObject>(Lane.Receipt));
    }
    if(!HasAction && !HasRaw && !HasWait && Requested.IsEmpty()) return Status(TEXT("invalid_plan"));
    // The positions the checks use, or every player's in every world. Refused here if they cannot fit.
    auto Data=MakeShared<FTraceData>();
    const auto Track=[&Data](const FString& View,const FString& Owner)
    {
        auto& Added=Data->Tracks.AddDefaulted_GetRef();
        Added.View=View;
        Added.Owner=Owner;
    };
    const FValues* Wanted=nullptr;
    if(Q->TryGetArrayField(TEXT("tracks"),Wanted))
    {
        if(Wanted->Num()>24) return Status(TEXT("invalid_track"));
        for(const auto& Item:*Wanted)
        {
            FString Name,View,Owner;
            if(!Item->TryGetString(Name) || !Name.Split(TEXT("/"),&View,&Owner) || !Find(View) ||
                !Find(Owner) || Find(Owner)->Seat!=Owner) return Status(TEXT("invalid_track"));
            Track(View,Owner);
        }
    }
    else for(const auto& View:Nodes) for(const auto& Owner:Nodes)
        if(!Owner.Seat.IsEmpty()) Track(View.Server ? FString(TEXT("@s")) : View.Seat,Owner.Seat);
    Data->Capacity=TimeoutMs/25+2;
    if(Strict) ++Data->Capacity;
    if(int64(Data->Capacity)*int64(sizeof(double)+Data->Tracks.Num()*sizeof(FVector))>TraceBytes)
        return Status(TEXT("trace_too_large"));
    if(Order.Num()>=16) {Retired.Add(Order[0]);Results.Remove(Order[0]);Requests.Remove(Order[0]);Order.RemoveAt(0);}
    Order.Add(Key);
    Requests.Add(Key,Encoded);
    Id=Key;
    Result=Status(TEXT("running"));
    Result->SetStringField(TEXT("id"),Id);
    Result->SetArrayField(TEXT("lanes"),Receipts);
    // Resolve each replica in its own world before input. Never copy an owner's
    // GUID into an unresolved view or report a pending replica as verified.
    FValues Identities;
    for(auto& View:Nodes) for(auto& Owner:Nodes)
    {
        if(Owner.Seat.IsEmpty()) continue;
        auto Row=Snapshot(View,Owner);
        Row->SetStringField(TEXT("seat"),Owner.Seat);
        Row->SetBoolField(TEXT("verified"),!Field(Row,TEXT("NetGUID")).IsEmpty());
        Identities.Add(MakeShared<FJsonValueObject>(Row));
    }
    Result->SetArrayField(TEXT("identities"),Identities);
    Result->SetObjectField(TEXT("baseline"),Network());
    Result->SetStringField(TEXT("target"),Target);
    Result->SetStringField(TEXT("server"),Find(TEXT("@s"))->Seat.IsEmpty()?TEXT("dedicated"):TEXT("listen"));
    if(Find(TEXT("@s"))->CleanupFailed) Result->SetBoolField(TEXT("modified"),true);
    Result->SetStringField(TEXT("route"),HasRaw ? (HasAction?TEXT("mixed"):TEXT("raw")) :
        HasAction ? TEXT("action") : TEXT("none"));
    Start=0;
    Active=true;
    TSet<TWeakObjectPtr<UWorld>> Worlds;
    for(const auto& Node:Nodes) Worlds.Add(Node.World);
    Diagnostics=MakeUnique<FRunDiagnostics>(MoveTemp(Worlds),ErrorHistory,MoveTemp(Allow));
    Paths.Reset();
    auto Error=Configure(Q,Setup);
    Result->SetObjectField(TEXT("network"),Network());
    if(!Error.IsEmpty()) {Stop(Error);return Result;}
    const FValues* Observers=nullptr;
    if(Q->TryGetArrayField(TEXT("events"),Observers))
    {
        if(Observers->Num()>12) {Stop(TEXT("observer_limit"));return Result;}
        for(const auto& V:*Observers)
        {
            if(V->Type!=EJson::Object) {Stop(TEXT("invalid_observer"));return Result;}
            auto Spec=V->AsObject();
            auto Peer=Field(Spec,TEXT("peer"));
            auto Name=Field(Spec,TEXT("event"));
            auto* View=Find(Peer);
            if(!View) {Stop(TEXT("peer_required"));return Result;}
            Observed.AddUnique(Peer);
            auto Off=FAdapters::ObservePeer(*View->World.Get(),Name,[this,Peer,Name](FObject Data){
                if(!Active) return;
                if(!Data || Events.Num()>=24) {Lost=true;return;}
                auto* Node=Find(Peer);
                if(!Node || !Start) return;
                auto Row=MakeShared<FJsonObject>();
                Row->SetStringField(TEXT("peer"),Peer);
                Row->SetStringField(TEXT("event"),Name);
                Row->SetStringField(TEXT("WorldId"),Node->Id);
                Row->SetNumberField(TEXT("PIEInstance"),Node->Instance);
                Row->SetNumberField(TEXT("tick"),Node->Tick);
                Row->SetNumberField(TEXT("ms"),HostMs()-Start);
                auto Copy=MakeShared<FJsonObject>();
                Copy->Values=Data->Values;
                for(const auto* Label:{TEXT("actor"),TEXT("target")})
                {
                    int32 Number;
                    if(!Integer(Data,Label,0,MAX_int32,Number)) continue;
                    FString Alias;
                    for(auto& Seat:Nodes) if(!Seat.Seat.IsEmpty() && Seat.State.IsValid() &&
                        Seat.State->GetPlayerId()==Number)
                    {
                        if(!Alias.IsEmpty()) {Lost=true;return;}
                        Alias=Seat.Seat;
                    }
                    if(Alias.IsEmpty()) {Lost=true;return;}
                    Copy->SetStringField(Label,Alias);
                }
                Row->SetObjectField(TEXT("fields"),Copy);
                Events.Add(MakeShared<FJsonValueObject>(Row));
                if(Capture && Capture->Enabled()) Capture->PeerEvent(Row);
            });
            if(!Off) {Stop(TEXT("observer_unavailable"));return Result;}
            Detach.Add(MoveTemp(Off));
        }
    }
    Lanes=MoveTemp(Pending);
    Driven=MoveTemp(Driving);
    Sampled=MoveTemp(Requested);
    Trial=Strict;
    if(Trial) Result->SetNumberField(TEXT("settle_ms"),ObserveMs);
    PointCount=0;
    for(auto& S:Sampled) Look(S,0);
    for(const auto& S:Sampled)
    {
        if(Trial && !S.Hidden && !S.Points.Last().Value.Available())
        {
            Result->SetStringField(TEXT("reason"),S.Points.Last().Value.Reason);
            Result->SetStringField(TEXT("unavailable_path"),S.Path.Key);
            Stop(TEXT("baseline_unavailable"));
            return Result;
        }
    }
    Paths=Data;
    StartFrame=GFrameCounter+1;
    Start=0;
    Deadline=HostMs()+TimeoutMs;
    Tail=ObserveMs;
    Late=MaxLate;
    Skew=MaxSkew;
    Joined=-1;
    Trace.Reset();
    Sample();
    return Status(TEXT("running"));
}

void FPeers::Before(UWorld* W,bool Connected)
{
    auto* N=Nodes.FindByPredicate([&](auto& V){return V.World.Get()==W;});
    if(!N) return;
    const double Now=HostMs();
    N->Gap=N->Last ? Now-N->Last : 0;
    N->Last=Now;
    ++N->Tick;
    if(!Active) return;
    if(Passive || Comparing) return;
    if(!Connected) return Stop(TEXT("interrupted"));
    if(const FString Why=Blocked(true); !Why.IsEmpty())
    {
        Result->SetStringField(TEXT("reason"),Why);
        return Stop(TEXT("interrupted"));
    }
#if DO_ENABLE_NET_TEST
    for(const auto& S:Restore) if(S.Driver.IsValid() && !SameSettings(S.Driver->PacketSimulationSettings,S.Applied))
        return Stop(TEXT("network_changed"));
#endif
    if(Now>=Deadline) return Stop(TEXT("timeout"));
    if(GFrameCounter<StartFrame) return;
    if(!Start)
    {
        Start=Now;
        Result->SetNumberField(TEXT("start_host_us"),Now*1000);
    }
    Check();
    for(auto& L:Lanes)
    {
        if(L.Seat!=N->Seat || !L.Left || Now<Start+L.Offset) continue;
        if(L.Previous!=INDEX_NONE && Lanes[L.Previous].Left) continue;
        const auto* D=DrivenSeat(L.Seat);
        if(!D || (D->Away && !L.Wait)) continue;
        if(L.Until)
        {
            if(L.PressedAt<0)
            {
                L.PressedAt=Now;
                L.Receipt->SetNumberField(TEXT("injected_ms"),Now-Start);
                L.Started=true;
            }
            continue;
        }
        if(L.Routed)
        {
            auto Error=L.Send(Now,Start,W->GetDeltaSeconds());
            if(!Error.IsEmpty()) return Stop(Error);
            L.Started=true;
            continue;
        }
        auto* Input=N->Inputs.Owner.Get();
        if(!Input || !L.Action.IsValid()) return Stop(TEXT("target_changed"));
        for(const auto& Mapping:N->Inputs.Entries)
            if(Mapping.Asset==L.Action && Input->IsPressed(Mapping.Key)) return Stop(TEXT("input_conflict"));
        if(L.First<0)
        {
            L.Receipt->SetNumberField(TEXT("injected_ms"),Now-Start);
            L.FirstSim=W->GetTimeSeconds();
            L.PreviousSim=L.FirstSim;
        }
        Input->InjectInputForAction(L.Action.Get(),FInputActionValue(L.Action->ValueType,L.Value));
        L.Injected=L.Started=true;
    }
}

void FPeers::Sample()
{
    if(!Paths) return;
    if(Paths->Ms.Num()>=Paths->Capacity) {Result->SetBoolField(TEXT("truncated"),true);return;}
    const double Ms=Start ? HostMs()-Start : 0;
    Paths->Ms.Add(Ms);
    for(auto& T:Paths->Tracks)
    {
        auto* View=Find(T.View);
        auto* Owner=Find(T.Owner);
        APawn* P=View && Owner ? Replica(*View,*Owner) : nullptr;
        FString Guid=P ? GuidOf(View->Driver.Get(),P) : FString();
        auto* Span=T.Spans.Num() ? &T.Spans.Last() : nullptr;
        // A listen host with nobody connected gives its own pawn no network ID, and has no other view of it.
        if(P && Guid.IsEmpty() && View->Server && (!View->Driver.IsValid() || View->Driver->ClientConnections.IsEmpty()))
            Guid=FString::Printf(TEXT("local%u"),P->GetUniqueID());
        if(P && Span && Span->Actor==P) Guid=Span->Pawn;
        if(Guid.IsEmpty()) P=nullptr;
        if(!P)
        {
            if(Span && Span->Gone<0) Span->Gone=Ms;
        }
        else if(Span && Span->Pawn==Guid)
        {
            Span->Gone=-1;    // Missing for a moment, not replaced.
            Span->Last=P->GetActorLocation();
        }
        else if(T.Spans.Num()<8)
        {
            if(Span && Span->Gone<0) Span->Gone=Ms;
            T.Spans.Add(FSpan{Ms,-1,Guid,P->GetActorLocation(),P});
        }
        else
        {
            Result->SetBoolField(TEXT("truncated"),true);
            P=nullptr;
        }
        Paths->At.Add(P ? P->GetActorLocation() : FVector::ZeroVector);
        Paths->Have.Add(P!=nullptr);
    }
    SampleTime=HostMs();
}

void FPeers::After(UWorld* W,FObservationSink& Recorder)
{
    auto* N=Nodes.FindByPredicate([&](auto& V){return V.World.Get()==W;});
    if(!N) return;
    const double Now=HostMs();
    Observe(W,Recorder);
    if(!Active || !Start) return;
    if(Now>=Deadline) return Stop(TEXT("timeout"));
    Watch(*N,Now-Start);
    if(Comparing)
    {
        if(Now-Start>=Tail) Stop(TEXT("completed"));
        return;
    }
    Waits(*N,Now);
    if(Passive)
    {
        if(Find(ScanView)!=N || Now-LastScan<40) return;
        LastScan=Now;
        AActor* Actor=Scanned.Get();
        if(Bound && !Actor) return Stop(TEXT("lost"));
        if(!Actor && !ScanClass.IsEmpty())
        {
            int32 Count=0;
            for(TActorIterator<AActor> It(W);It;++It)
            {
                if(++Count>8192) return Stop(TEXT("scan_limit"));
                if(!It->GetIsReplicated() || It->GetClass()->GetName()!=ScanClass) continue;
                if(Actor) return Stop(TEXT("ambiguous"));
                Actor=*It;
            }
        }
        if(!Actor && !ScanOwner.IsEmpty())
        {
            if(auto* Owner=Find(ScanOwner)) Actor=Resolve(*N,*Owner);
        }
        if(Actor)
        {
            Scanned=Actor;
            Bound=true;
            auto Row=MakeShared<FJsonObject>();
            const auto Guid=GuidOf(N->Driver.Get(),Actor);
            Row->SetStringField(TEXT("NetGUID"),Guid);
            Row->SetStringField(TEXT("mapping"),Guid.IsEmpty()?TEXT("pending"):TEXT("assigned"));
            Row->SetStringField(TEXT("NetRole"),Role(Actor));
            Row->SetStringField(TEXT("WorldId"),N->Id);
            Row->SetNumberField(TEXT("PIEInstance"),N->Instance);
            Row->SetStringField(TEXT("peer"),ScanView);
            Row->SetNumberField(TEXT("tick"),N->Tick);
            Row->SetNumberField(TEXT("host_us"),Now*1000);
            Row->SetNumberField(TEXT("ms"),Now-Start);
            FSample::Vector(Row,TEXT("pos"),Actor->GetActorLocation());
            Trace.Add(MakeShared<FJsonValueObject>(Row));
        }
        if(Now-Start>=Tail) Stop(Bound?TEXT("completed"):TEXT("unmapped"));
        return;
    }
    double Low=DBL_MAX,High=-DBL_MAX;
    bool Done=true;
    for(auto& L:Lanes)
    {
        const auto* D=L.Seat==N->Seat ? DrivenSeat(L.Seat) : nullptr;
        // A pawn replaced during this tick is settled before the next one. Its input is not judged.
        const bool Replaced=D && !L.Wait && (!N->Controller.IsValid() || N->Controller->GetPawn()!=D->Pawn.Get());
        if(L.Seat==N->Seat && L.Injected && Replaced) L.Injected=false;
        if(L.Seat==N->Seat && L.Injected)
        {
            L.Injected=false;
            if(L.Routed)
            {
                auto Error=L.Observe(Now,Start);
                if(!Error.IsEmpty()) return Stop(Error);
            }
            else if(!N->Inputs.Owner.IsValid() || !L.Action.IsValid() || !N->Inputs.Owner->GetActionValue(L.Action.Get()).IsNonZero())
                return Stop(TEXT("input_unobserved"));
            if(L.First<0)
            {
                L.First=Now-Start;
                L.Receipt->SetNumberField(TEXT("observed_ms"),L.First);
                L.Receipt->SetNumberField(TEXT("gap_ms"),N->Gap);
                auto* View=W->GetGameViewport();
                L.Receipt->SetBoolField(TEXT("focused"),View && View->Viewport && View->Viewport->HasFocus());
            }
            if(!L.Routed)
            {
                ++L.ActionTicks;
                if(L.HoldSeconds>0)
                {
                    const double Elapsed=W->GetTimeSeconds()-L.FirstSim;
                    L.MaxStep=FMath::Max(L.MaxStep,W->GetTimeSeconds()-L.PreviousSim);
                    L.PreviousSim=W->GetTimeSeconds();
                    L.Receipt->SetNumberField(TEXT("max_step_s"),L.MaxStep);
                    L.Receipt->SetNumberField(TEXT("simulation_s"),Elapsed);
                    L.Receipt->SetNumberField(TEXT("ticks"),L.ActionTicks);
                    if(Elapsed>=L.HoldSeconds) L.Left=0;
                }
                else --L.Left;
            }
            if(!L.Left) L.Receipt->SetNumberField(TEXT("last_ms"),Now-Start);
        }
        Done &= L.Left==0;
        if(L.Previous!=INDEX_NONE || L.First<0 || L.Deferred) continue;
        Low=FMath::Min(Low,L.First-L.Offset);
        High=FMath::Max(High,L.First-L.Offset);
    }
    if(Detach.IsEmpty() && Now-SampleTime>=25) Sample();
    if(!Done) return;
    if(Joined<0)
    {
        Joined=Now;
        if(Trial)
        {
            PendingViews.Add(TEXT("@s"));
            for(const auto& D:Driven) PendingViews.Add(D.Seat);
            for(const auto& S:Sampled) if(!S.Hidden) PendingViews.Add(S.Path.Machine);
        }
        Result->SetNumberField(TEXT("join_ms"),Joined-Start);
        if(High<Low) High=Low=0;    // No first step was observed, so there is no skew to judge.
        Result->SetNumberField(TEXT("skew_ms"),High-Low);
        if(High-Low>Skew || High>Late) return Stop(TEXT("timing_missed"));
    }
    if(Now-Joined<Tail) return;
    if(Trial)
    {
        if(N->Server) PendingViews.Remove(TEXT("@s"));
        PendingViews.Remove(N->Seat);
        for(const auto& View:PendingViews) if(!Find(View)) return Stop(TEXT("player_left"));
        if(!PendingViews.IsEmpty()) return;
        if(SampleTime<Now) Sample();
        Result->SetNumberField(TEXT("ran_ms"),Now-Start);
    }
    Stop(TEXT("completed"));
}
}
