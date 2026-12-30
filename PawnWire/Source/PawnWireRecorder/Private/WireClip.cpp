// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireClip.h"
#include "Windows/WindowsHWrapper.h"
#include "PlayState.h"
#include "WireJson.h"
#include "Serialization/JsonSerializer.h"
#include "HAL/FileManager.h"
#include "Misc/FileHelper.h"
#include "Misc/Crc.h"
#include "Algo/AllOf.h"

namespace PawnWire
{
static bool Store(const FString& Path, const FData& Object, int64& Bytes, FString& Checksum)
{
    PW_SPAN(Serialization);
    FString Text;
    auto Writer = TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
    if (!FJsonSerializer::Serialize(Object.ToSharedRef(), Writer)) return false;
    FTCHARToUTF8 Utf8(*Text);
    Bytes = Utf8.Length();
    if (Bytes > 8 * 1024 * 1024) return false;
    Checksum = FString::Printf(TEXT("%08x"), FCrc::MemCrc32(Utf8.Get(), Utf8.Length()));
    const FString Temp = Path + TEXT(".part");
    if (!FFileHelper::SaveStringToFile(Text, *Temp, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM)) return false;
#if PW_TEST_HOST
    if (Path.EndsWith(TEXT("manifest.json")) && FParse::Param(FCommandLine::Get(),TEXT("PawnWirePauseBeforePublish")))
        FPlatformProcess::Sleep(15.f);
    if (FParse::Param(FCommandLine::Get(),TEXT("PawnWireWriterSmoke")))
    {
        static bool Injected=false;
        const bool Manifest=Path.EndsWith(TEXT("manifest.json"));
        if (!Injected && Manifest==FParse::Param(FCommandLine::Get(),TEXT("PawnWireFailManifest")))
        {
            Injected=true;
            FPlatformProcess::Sleep(.25f);
            return false;
        }
    }
#endif
    return IFileManager::Get().Move(*Path, *Temp, true, true, false, true);
}

FString FClipWriter::Directory()
{
    return FPlatformMisc::GetEnvironmentVariable(TEXT("LOCALAPPDATA")) / TEXT("PawnWire/Clips");
}

// Delete only flat PawnWire clip directories. Never follow junctions or recurse.
static bool DeleteClip(const FString& Id, const FString& Project)
{
    if (Id.Len()!=16 || !Algo::AllOf(Id, [](TCHAR C){return FChar::IsHexDigit(C);})) return false;
    const FString Root = FClipWriter::Directory();
    const FString Dir = Root / Id;
    const FString Manifest = Dir / TEXT("manifest.json");
    for (const auto& Path : {FPaths::GetPath(Root), Root, Dir, Manifest})
        if (::GetFileAttributesW(*Path) & FILE_ATTRIBUTE_REPARSE_POINT) return false;

    auto& Files = IFileManager::Get();
    FString Text;
    if (Files.FileSize(*Manifest)>8*1024*1024 || !FFileHelper::LoadFileToString(Text,*Manifest)) return false;
    FData Data;
    if (!ReadJson(Text,Data) ||
        Field(Data,TEXT("project"))!=Project || Field(Data,TEXT("id"))!=Id) return false;

    TArray<FString> Entries;
    Files.FindFiles(Entries,*(Dir/TEXT("*")),true,true);
    for (const auto& Name : Entries)
    {
        FString Base = Name;
        Base.RemoveFromEnd(TEXT(".part"));
        if (Base!=TEXT("manifest.json") && Base!=TEXT("shared.json") && Base!=TEXT("withdrawn.json") &&
            !(Base.Len()==10 && Base.EndsWith(TEXT(".json")) &&
              Algo::AllOf(Base.Left(5),[](TCHAR C){return FChar::IsDigit(C); }))) return false;
        if (::GetFileAttributesW(*(Dir/Name)) & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_READONLY)) return false;
    }
    // Revoke access first. Keep the manifest until the blocks are gone so failures can be retried.
    if (!Files.Delete(*(Dir/TEXT("shared.json")),false)) return false;
    for (const auto& Name : Entries)
        if (Name!=TEXT("manifest.json") && Name!=TEXT("shared.json") && !Files.Delete(*(Dir/Name),true)) return false;
    return Files.Delete(*Manifest,true) && Files.DeleteDirectory(*Dir,false,false);
}

void FClipWriter::Remove(TArray<FString> Ids)
{
    Pipe.Launch(UE_SOURCE_LOCATION, [this,Ids=MoveTemp(Ids),Project=FString(FApp::GetProjectName())] {
        TArray<FString> Done;
        for (const auto& Id : Ids) if (DeleteClip(Id,Project)) Done.Add(Id);
        Used = -1;
        Removed.Enqueue(MoveTemp(Done));
    });
}

void FClipWriter::BeginSession()
{
    // Never walk up into a parent repository or run a shell in a project.
    const FString Dir = FPaths::ConvertRelativePathToFull(FPaths::ProjectDir()) / TEXT(".git");
    Pipe.Launch(UE_SOURCE_LOCATION, [this,Dir] {
        Revision = TEXT("unknown");
        FString Ref;
        if (!FFileHelper::LoadFileToString(Ref,*(Dir/TEXT("HEAD")))) return;
        Ref.TrimStartAndEndInline();
        if (Ref.RemoveFromStart(TEXT("ref: ")))
        {
            if (!Ref.StartsWith(TEXT("refs/heads/")) || Ref.Contains(TEXT("..")) ||
                Ref.Contains(TEXT("\\")) || Ref.Contains(TEXT(":"))) return;
            const FString Path = Dir / Ref;
            if (!FFileHelper::LoadFileToString(Ref,*Path)) return;
            Ref.TrimStartAndEndInline();
        }
        if ((Ref.Len()==40 || Ref.Len()==64) && Algo::AllOf(Ref,[](TCHAR C){return FChar::IsHexDigit(C);}))
            Revision = Ref;
    });
}

static FData Row(const FObservation& E, double Start)
{
    auto R = MakeShared<FJsonObject>();
    if(!E.PeerWorld.IsNone())
    {
        R->SetStringField(TEXT("WorldId"),E.PeerWorld.ToString());
        if(!E.ReplicaGuid.IsEmpty()) R->SetStringField(TEXT("NetGUID"),E.ReplicaGuid);
        if(E.Track==TEXT("peers") && !E.Look.IsZero()) FSample::Vector(R,TEXT("aim"),E.Look);
        if(!E.Role.IsNone()) R->SetStringField(TEXT("NetRole"),E.Role.ToString());
        if(E.Track!=TEXT("keys")) FSample::Vector(R,E.Track==TEXT("peer_input") ? TEXT("value") : TEXT("pos"),E.Position);
    }
    R->SetNumberField(TEXT("t"), E.Time - Start);
    R->SetNumberField(TEXT("sim"), E.Sim);
    R->SetNumberField(TEXT("tick"), E.Tick);
    R->SetNumberField(TEXT("seq"), E.Seq);
    R->SetStringField(TEXT("event"), E.Kind.ToString());
    R->SetStringField(TEXT("source"), E.Source.ToString());
    if(E.Source==TEXT("process_log") || E.Source==TEXT("process_delegate") || E.Source==TEXT("process_counter"))
        R->SetStringField(TEXT("scope"),TEXT("shared/unknown"));
    if (!E.Action.IsNone()) R->SetStringField(TEXT("action"), E.Action.ToString());
    if (E.Count > 1)
    {
        R->SetNumberField(TEXT("count"), E.Count);
        R->SetNumberField(TEXT("last"), E.Last - Start);
    }
    if (E.Track == TEXT("motion") && E.Kind == TEXT("sample"))
    {
        FSample::Vector(R, TEXT("pos"), E.Position);
        if (E.HasVelocity) FSample::Vector(R, TEXT("velocity"), E.Velocity);
        else R->SetStringField(TEXT("velocity_unavailable"),TEXT("missing_or_invalid_source"));
        FSample::Vector(R, TEXT("eye"), E.Eye);
        FSample::Vector(R, TEXT("look"), E.Look);
        R->SetNumberField(TEXT("fov"), E.Fov);
        if (E.HasGround) R->SetBoolField(TEXT("grounded"), E.Grounded);
    }
    if (E.Track == TEXT("actions") && E.Kind==TEXT("value")) FSample::Vector(R, TEXT("value"), E.Position);
    if (E.Track == TEXT("keys") && !E.Action.IsNone())
    {
        R->RemoveField(TEXT("action"));
        R->SetStringField(TEXT("key"), E.Action.ToString());
        if (E.Kind == TEXT("axis")) R->SetNumberField(TEXT("value"),E.Position.X);
    }
    if (E.Track==TEXT("actors") && E.Kind==TEXT("travel")) R->SetNumberField(TEXT("from"),E.Last-Start);
    if (E.Detail) R->SetObjectField(TEXT("data"), E.Detail);
    return R;
}

void FClipWriter::Encode(FClip& C, const FChunk& Block, double Through)
{
    PW_SPAN(Worker);
    PW_RECORDER_MEMORY();
    if (!C.Error.IsEmpty() || Block.End < C.Start || Block.Start > Through) return;
    if (Used < 0)
    {
        Used = 0;
        TArray<FString> Files;
        IFileManager::Get().FindFilesRecursive(Files, *Directory(), TEXT("*"), true, false);
        for (const auto& File : Files) Used += FMath::Max<int64>(0, IFileManager::Get().FileSize(*File));
    }
    if (!C.bCreated)
    {
        auto& Files=IFileManager::Get();
        if (Files.DirectoryExists(*C.Root) || !Files.MakeDirectory(*C.Root,true))
        {
            C.Error=TEXT("storage_unavailable");
            return;
        }
        C.bCreated=true;
    }
    if (C.Revision == TEXT("unknown")) C.Revision = Revision;
    for (const auto& Loss : Block.Lost) C.Gaps.FindOrAdd(Loss.Key) += Loss.Value;
    for (const auto& Pair : Block.LossWindows)
        C.LossWindows.FindOrAdd(Pair.Key).Include(Pair.Value.Reason, Pair.Value.First, Pair.Value.Last);
    auto Held = Block.Held;
    auto Keys = Block.Keys;
    auto Pad = Block.Pad;
    TMap<FName,FValues> Tracks;
    TMap<FName,TSet<FString>> Objects;
    // Group identical warnings only after window filtering. Never modify a shared history block.
    TMap<FString,FData> Warnings;
    double TravelFrom=BIG_NUMBER;
    for (const auto& E : Block.Rows)
    {
        if (E.Time < C.Start)
        {
            if (E.Track == TEXT("keys"))
            {
                if (E.Kind == TEXT("down")) Keys.Add(E.Action);
                if (E.Kind == TEXT("up")) Keys.Remove(E.Action);
                if (E.Kind == TEXT("reset")) {Keys.Reset(); Pad.Reset();}
                if (E.PadAxis)
                {
                    if (E.Position.X==0) Pad.Remove(E.Action);
                    else Pad.Add(E.Action,float(E.Position.X));
                }
            }
            if (E.Track == TEXT("actions"))
            {
                if (E.Kind == TEXT("reset")) Held.Reset();
                else Held.Add(E.Action, E.Position);
            }
            continue;
        }
        if (E.Time > Through) continue;
        // A travel row summarizes an interval. Never export its pre-window positions.
        if (E.Kind==TEXT("travel") && E.Track==TEXT("actors") && E.Last<C.Start)
        {
            ++C.Gaps.FindOrAdd(E.Track);
            // Only identify the boundary. Never expose the pre-window timestamp.
            C.LossWindows.FindOrAdd(E.Track).Include(TEXT("window_boundary"), C.Start, C.Start);
            continue;
        }
        if (E.Track==TEXT("actors") && E.Kind==TEXT("travel")) TravelFrom=FMath::Min(TravelFrom,E.Last-C.Start);
        if (E.Track==TEXT("adapters") && E.Detail && E.Detail->HasField(TEXT("through_tick")))
            C.bDenseSamples = true;
        C.Totals.FindOrAdd(E.Track) += E.Count;
        FData Encoded;
        if (E.Source==TEXT("process_log") && E.Kind==TEXT("warning") && E.Detail &&
            Field(E.Detail,TEXT("message"))!=TEXT("[redacted]"))
        {
            const FString Key=Field(E.Detail,TEXT("category"))+TEXT("\n")+Field(E.Detail,TEXT("message"));
            auto& Group=Warnings.FindOrAdd(Key);
            if (Group)
            {
                double Count=1;
                Group->TryGetNumberField(TEXT("count"),Count);
                Group->SetNumberField(TEXT("count"),Count+E.Count);
                Group->SetNumberField(TEXT("last"),E.Last-C.Start);
                if (C.Highlights.Contains(E.Kind)) C.Highlights[E.Kind]+=E.Count;
                continue;
            }
            Group=Encoded=Row(E,C.Start);
        }
        else Encoded=Row(E,C.Start);
        if (E.Track==TEXT("motion") && E.Kind==TEXT("sample")) ++C.MotionSamples;
        if (E.Track==TEXT("motion") && (E.Kind==TEXT("unpossessed") || !E.HasVelocity))
            C.NeedsPawnSchema=true;
        // A post-roll boundary may cut a run. Never extrapolate a tick from wall time.
        if (E.Track==TEXT("adapters") && E.Kind==TEXT("snapshot") && E.Last>E.Time)
        {
            if (E.Last<=Through) Encoded->SetNumberField(TEXT("last"),E.Last-C.Start);
            else
            {
                auto Copy=MakeShared<FJsonObject>();
                Copy->Values=E.Detail->Values;
                Copy->SetNumberField(TEXT("through_tick"),E.Tick);
                Copy->SetBoolField(TEXT("clipped"),true);
                Encoded->SetObjectField(TEXT("data"),Copy);
            }
        }
        Tracks.FindOrAdd(E.Track).Add(MakeShared<FJsonValueObject>(Encoded));
        const bool IsButton = E.Track==TEXT("keys");
        const bool Wheel = IsButton && (E.Action==TEXT("MouseScrollUp") || E.Action==TEXT("MouseScrollDown"));
        if (IsButton && E.Kind==TEXT("axis") && (E.Action==TEXT("MouseX") || E.Action==TEXT("MouseY"))) ++C.Mouse;
        if (Wheel && E.Kind==TEXT("down")) { if (E.Action==TEXT("MouseScrollUp")) ++C.WheelUp; else ++C.WheelDown; }
        if ((E.Track==TEXT("diagnostics") || E.Kind==TEXT("bookmark") || E.Kind==TEXT("montage_start") ||
            E.Kind==TEXT("destroy") || E.Kind==TEXT("spawn_aim") || E.Kind==TEXT("spawn_forward") ||
            (IsButton && E.Kind==TEXT("down") && !Wheel && E.Action!=TEXT("W") && E.Action!=TEXT("A") && E.Action!=TEXT("S") && E.Action!=TEXT("D"))) &&
            C.Timeline.Num()<128)
        {
            auto Point = MakeShared<FJsonObject>();
            if (IsButton) Point->SetStringField(TEXT("key"),E.Action.ToString());
            Point->SetStringField(TEXT("track"), E.Track.ToString().ToLower());
            Point->SetStringField(TEXT("event"), E.Kind.ToString().ToLower());
            Point->SetStringField(TEXT("id"), FString::Printf(TEXT("e%lld"),E.Seq));
            Point->SetNumberField(TEXT("s"), FMath::RoundToDouble((E.Time-C.Start)*1000)/1000);
            C.Timeline.Add(MakeShared<FJsonValueObject>(Point));
        }
        if (E.Track != TEXT("objects") && E.Kind != TEXT("travel") && E.Kind != TEXT("sample") && E.Kind != TEXT("value") && C.Highlights.Num() < 32)
            C.Highlights.FindOrAdd(E.Kind) += E.Count;
        if (E.Detail)
        {
            for (auto Key : {TEXT("object"), TEXT("owner")})
            {
                FString Name;
                if (E.Detail->TryGetStringField(Key, Name)) Objects.FindOrAdd(E.Track).Add(Name);
            }
        }
    }
    // A block touching the cut contributes only its retained events, never an expired baseline.
    if (Block.End==C.Start && Block.Start<C.Start) { Held.Reset(); Keys.Reset(); Pad.Reset(); }
    if (Keys.Num() || Pad.Num()) Tracks.FindOrAdd(TEXT("keys"));
    for (const auto& H : Held)
        if (!H.Value.IsNearlyZero()) { Tracks.FindOrAdd(TEXT("actions")); break; }
    for (const auto& Pair : Tracks)
    {
        if (C.Index.Num() >= 12000 || Used >= Quota) { C.Error = TEXT("quota"); return; }
        auto Payload = MakeShared<FJsonObject>();
        if (Block.Possession && (Pair.Key==TEXT("actions") || Pair.Key==TEXT("motion") ||
            Pair.Key==TEXT("input") || Pair.Key==TEXT("keys")))
        {
            if (!C.FirstPossession) C.FirstPossession=Block.Possession;
            C.NeedsPawnSchema |= Block.Generic || Block.NoBody || C.FirstPossession!=Block.Possession;
            Payload->SetNumberField(TEXT("possession"),Block.Possession);
            Payload->SetStringField(TEXT("body_kind"),Block.NoBody ? TEXT("none") : Block.Generic ? TEXT("pawn") : TEXT("character"));
        }
        Payload->SetArrayField(TEXT("rows"), Pair.Value);
        if (Pair.Key==TEXT("keys") && Pad.Num())
        {
            auto Base=MakeShared<FJsonObject>();
            for (const auto& Axis:Pad) Base->SetNumberField(Axis.Key.ToString(),Axis.Value);
            Payload->SetObjectField(TEXT("axes"),Base);
            C.NeedsPawnSchema=true;
        }
        if (Pair.Key == TEXT("actions"))
        {
            auto Base = MakeShared<FJsonObject>();
            for (const auto& H : Held) if (!H.Value.IsNearlyZero()) FSample::Vector(Base, H.Key.ToString(), H.Value);
            Payload->SetObjectField(TEXT("held"), Base);
        }
        if (Pair.Key == TEXT("keys") && Keys.Num())
        {
            auto Base = MakeShared<FJsonObject>();
            for (FName Key : Keys) Base->SetBoolField(Key.ToString(),true);
            Payload->SetObjectField(TEXT("held"),Base);
        }
        if (!C.Metadata.Grow(4096)) { C.Error=TEXT("metadata_budget"); return; }
        const auto File = FString::Printf(TEXT("%05d.json"), C.Index.Num());
        FString Crc;
        int64 Size = 0;
        if (!Store(C.Root / File, Payload, Size, Crc)) { C.Error = TEXT("block_write_failed"); return; }
        Used += Size;
        C.Size += Size;
        auto I = MakeShared<FJsonObject>();
        I->SetStringField(TEXT("file"), File);
        I->SetStringField(TEXT("crc"), Crc);
        I->SetStringField(TEXT("track"), Pair.Key.ToString().ToLower());
        I->SetNumberField(TEXT("from"), FMath::Max(0., Block.Start - C.Start));
        I->SetNumberField(TEXT("to"), FMath::Min(Block.End, Through) - C.Start);
        I->SetNumberField(TEXT("n"), Pair.Value.Num());
        if (Pair.Key==TEXT("actors") && TravelFrom<BIG_NUMBER) I->SetNumberField(TEXT("travel_from"),TravelFrom);
        if (auto* Names = Objects.Find(Pair.Key))
        {
            FValues List;
            if (Names->Num() <= 32)
            {
                for (const auto& Name : *Names) List.Add(MakeShared<FJsonValueString>(Name));
                I->SetArrayField(TEXT("objects"), List);
            }
        }
        if (Pair.Value.Num())
        {
            I->SetNumberField(TEXT("first"), Pair.Value[0]->AsObject()->GetNumberField(TEXT("seq")));
            I->SetNumberField(TEXT("last"), Pair.Value.Last()->AsObject()->GetNumberField(TEXT("seq")));
        }
        C.Index.Add(MakeShared<FJsonValueObject>(I));
    }
}

// The game thread is the only producer. The pipe only releases reservations.
// History is capped at 36 MiB for PIE peers and 60 MiB for standalone play.
bool FClipWriter::Reserve(const FClip& C, int64 Cost)
{
    if (Pending.load()+Cost > (C.Network ? 48 : 96)*1024*1024) return false;
    Pending += Cost;
    return true;
}

void FClipWriter::FailCapacity(TSharedPtr<FClip> C)
{
    if (C->bQueueFailed) return;
    C->bQueueFailed=true;
    Pipe.Launch(UE_SOURCE_LOCATION,[C]{
        if (C->Error.IsEmpty()) C->Error=TEXT("capture_budget");
    });
}

bool FClipWriter::WriteHistory(TSharedPtr<FClip> C, const TArray<TSharedPtr<FChunk>>& History, double Through)
{
    int64 Cost=0;
    for (const auto& Block : History) Cost+=Block->Cost();
    if (!Reserve(*C,Cost)) return false;
    Pipe.Launch(UE_SOURCE_LOCATION,[this,C,History,Through,Cost] {
        for (const auto& Block : History) Encode(*C,*Block,Through);
        Pending-=Cost;
    });
    return true;
}

void FClipWriter::Write(TSharedPtr<FClip> C, TSharedPtr<const FChunk> B, double Through)
{
    if (C->bQueueFailed) return;
    const int64 Cost=B->Cost();
    if (!Reserve(*C,Cost))
    {
        C->bQueueFailed=true;
        Pipe.Launch(UE_SOURCE_LOCATION, [C]{
            if (C->Error.IsEmpty()) C->Error=TEXT("Recording failed. Save queue full. Wait for pending saves and try again.");
        });
        return;
    }
    Pipe.Launch(UE_SOURCE_LOCATION, [this,C,B,Through,Cost] {
        Encode(*C, *B, Through);
        Pending -= Cost;
    });
}

void FReceipt::Describe(const FData& M)
{
    const FString Mode = Field(M,TEXT("mode"));
    const bool Manual = Mode == TEXT("Manual");
    const FString Title = Manual ? TEXT("Record / Full") :
        Mode.IsEmpty() ? TEXT("Legacy") : TEXT("Save / ") + Mode;
    auto Flag = [&](const TCHAR* Key) -> const TCHAR* {
        bool Value;
        return M->TryGetBoolField(Key, Value) ? (Value ? TEXT("Yes") : TEXT("No")) : TEXT("Unknown");
    };
    double Duration=0, Drops=0, Requested=0, Actual=0, Size=0;
    M->TryGetNumberField(TEXT("duration"), Duration);
    M->TryGetNumberField(TEXT("drops"), Drops);
    M->TryGetNumberField(TEXT("bytes"), Size);
    const bool TailKnown = M->TryGetNumberField(TEXT("tail_requested"), Requested) &&
                           M->TryGetNumberField(TEXT("tail_actual"), Actual);
    const FString Tail = Manual ? TEXT("N/A") : !TailKnown ? TEXT("Unknown") :
        Requested > 0 ? FString::Printf(TEXT("%.1f / %.1f s"),Actual,Requested) : TEXT("Off");
    const FData* Counts = nullptr;
    const int32 Tracks = M->TryGetObjectField(TEXT("counts"), Counts) && *Counts ? (*Counts)->Values.Num() : 0;
    Summary = FString::Printf(TEXT("%s   %.1fs   %.0f drops   %s"), *Title, Duration, Drops, *Field(M,TEXT("map")));
    Details = FString::Printf(TEXT("%s  |  %s  |  %.1fs  |  %.0f drops  |  %d tracks  |  %.2f MiB\n")
        TEXT("Keys enabled: %s   |   Tail (actual / requested): %s\n")
        TEXT("Every-tick at %s: %s   |   Every-tick samples: %s"),
        *Field(M,TEXT("map")), *Title, Duration, Drops, Tracks, Size/1048576.,
        Flag(TEXT("viewport_keys")), *Tail, Manual ? TEXT("start") : TEXT("save"),
        Flag(TEXT("every_tick_requested")), Flag(TEXT("every_tick_samples")));
}

void FClipWriter::Finish(TSharedPtr<FClip> C, double End, int64 Lost, double P95, double Peak)
{
    Pipe.Launch(UE_SOURCE_LOCATION, [this,C,End,P95,Peak] {
        PW_SPAN(Worker);
        PW_RECORDER_MEMORY();
        auto M = MakeShared<FJsonObject>();
        M->SetNumberField(TEXT("schema"), C->NeedsPawnSchema ? 2 : 1);
        if (C->NeedsPawnSchema) M->SetNumberField(TEXT("motion_samples"),C->MotionSamples);
        if(C->Network) M->SetObjectField(TEXT("network"),C->Network);
        M->SetBoolField(TEXT("viewport_keys"),C->bKeys || C->Totals.Contains(TEXT("keys")));
        M->SetBoolField(TEXT("every_tick_requested"), C->bEveryTickRequested);
        M->SetBoolField(TEXT("every_tick_samples"), C->bDenseSamples);
        M->SetStringField(TEXT("plugin"), C->PluginVersion);
        const FDateTime SavedUtc = FDateTime::UtcNow();
        M->SetStringField(TEXT("saved_utc"), SavedUtc.ToIso8601());
        M->SetStringField(TEXT("engine"), FEngineVersion::Current().ToString());
        M->SetStringField(TEXT("build"), C->Build);
        M->SetStringField(TEXT("revision"), C->Revision);
        M->SetStringField(TEXT("project"), C->Project);
        M->SetStringField(TEXT("map"), C->Map);
        M->SetStringField(TEXT("world"), C->World);
        M->SetStringField(TEXT("mode"), C->Mode);
        M->SetStringField(TEXT("capture_detail"), C->Detail);
        M->SetStringField(TEXT("id"), C->Id);
        M->SetNumberField(TEXT("duration"), End-C->Start);
        M->SetNumberField(TEXT("save"), C->Press ? C->Press-C->Start : End-C->Start);
        M->SetNumberField(TEXT("marker_seq"), C->MarkerSeq);
        M->SetNumberField(TEXT("mouse_axes"),C->Mouse);
        M->SetNumberField(TEXT("wheel_up"),C->WheelUp);
        M->SetNumberField(TEXT("wheel_down"),C->WheelDown);
        M->SetArrayField(TEXT("highlights"), C->Timeline);
        M->SetNumberField(TEXT("tail_requested"), C->Tail);
        M->SetNumberField(TEXT("tail_actual"), C->Tail ? FMath::Clamp(End-C->Press,0.,C->Tail) : 0.);
        int64 LocalDrops = 0;
        for (const auto& Gap : C->Gaps) LocalDrops += Gap.Value;
        M->SetNumberField(TEXT("drops"), LocalDrops);
        auto Loss = MakeShared<FJsonObject>();
        for (const auto& Gap : C->Gaps) Loss->SetNumberField(Gap.Key.ToString().ToLower(), Gap.Value);
        M->SetObjectField(TEXT("gaps"), Loss);
        auto Windows = MakeShared<FJsonObject>();
        for (const auto& Pair : C->LossWindows)
        {
            auto Window = MakeShared<FJsonObject>();
            Window->SetStringField(TEXT("reason"), Pair.Value.Reason.ToString().ToLower());
            Window->SetNumberField(TEXT("first"), FMath::Clamp(Pair.Value.First, C->Start, End)-C->Start);
            Window->SetNumberField(TEXT("last"), FMath::Clamp(Pair.Value.Last, C->Start, End)-C->Start);
            Windows->SetObjectField(Pair.Key.ToString().ToLower(), Window);
        }
        M->SetObjectField(TEXT("loss_windows"), Windows);
        M->SetStringField(TEXT("live_coding"), TEXT("unknown"));
        M->SetStringField(TEXT("source_dirty"), TEXT("unknown"));
        M->SetStringField(TEXT("presentation"),TEXT("nearby_world_and_tracked"));
        M->SetNumberField(TEXT("sample_p95_us"), P95);
        M->SetNumberField(TEXT("sample_peak_us"), Peak);
        M->SetNumberField(TEXT("bytes"), C->Size);
        M->SetArrayField(TEXT("blocks"), C->Index);
        auto Totals = MakeShared<FJsonObject>();
        for (const auto& It : C->Totals) Totals->SetNumberField(It.Key.ToString().ToLower(),It.Value);
        M->SetObjectField(TEXT("counts"), Totals);
        auto Events = MakeShared<FJsonObject>();
        for (const auto& It : C->Highlights) Events->SetNumberField(It.Key.ToString().ToLower(),It.Value);
        M->SetObjectField(TEXT("events"), Events);
        FString Crc;
        int64 Size = 0;
        if (C->Error.IsEmpty() && !Store(C->Root / TEXT("manifest.json"), M, Size, Crc))
            C->Error = TEXT("manifest_write_failed");
#if PW_TEST_HOST
        if (C->Error.IsEmpty() && FParse::Param(FCommandLine::Get(),TEXT("PawnWirePauseAfterPublish")))
            FPlatformProcess::Sleep(15.f);
#endif
        Used += Size;
        if (!C->Error.IsEmpty() && C->bCreated)
        {
            // Only unlink names this writer produced, including a possible unfinished block.
            auto& Files=IFileManager::Get();
            for (int32 I=0; I<=C->Index.Num(); ++I)
            {
                const FString Path=C->Root / FString::Printf(TEXT("%05d.json"),I);
                if (I<C->Index.Num()) Files.Delete(*Path,false);
                else Files.Delete(*(Path+TEXT(".part")),false);
            }
            Files.Delete(*(C->Root/TEXT("manifest.json.part")),false);
            if (!Files.DeleteDirectory(*C->Root,false,false)) C->Error+=TEXT(" Partial files remain in ")+C->Id;
            Used=-1;
        }
        FReceipt Receipt{C->Id, C->Error, {}, SavedUtc, C->Network.IsValid()};
        Receipt.Describe(M);
        Finished.Enqueue(MoveTemp(Receipt));
    });
}
}
