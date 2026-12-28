// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LiveArt.h"
#include "Traversal.h"
#include "Engine/GameViewportClient.h"
#include "Engine/LocalPlayer.h"
#include "GameFramework/PlayerController.h"
#include "SceneView.h"
#include "UnrealClient.h"
#include "Animation/AnimInstance.h"
#include "Animation/AnimMontage.h"
#include "Components/SceneComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
#include "GameFramework/Character.h"
#include "FXSystemAsset.h"
#include "FXSystemComponent.h"
#include "Materials/MaterialInterface.h"
#include "Dom/JsonObject.h"
#include "GameFramework/WorldSettings.h"
#include "Misc/App.h"
#include "UObject/UObjectHash.h"

bool UPawnWireArtListener::Matches(UFXSystemComponent* FX) const
{
    return IsValid(FX) && FX->IsRegistered() && FX->GetOwner()==FXOwner.Get() && Named(FX);
}

bool UPawnWireArtListener::Named(UFXSystemComponent* FX) const
{
    return FXFilter.IsEmpty() || FX->GetName().Contains(FXFilter) ||
        (FX->GetFXSystemAsset() && FX->GetFXSystemAsset()->GetName().Contains(FXFilter));
}

bool UPawnWireArtListener::Related(UFXSystemComponent* FX) const
{
    auto Belongs=[this](const AActor* A)
    {
        return A && FXOwner.IsValid() && (A==FXOwner.Get() || A->IsAttachedTo(FXOwner.Get()));
    };
    return Belongs(FX->GetOwner()) || (FX->GetAttachParent() && Belongs(FX->GetAttachParent()->GetOwner()));
}

// Effects spawned at a location, pooled or not, belong to WorldSettings. With pooling off they have no owner.
static bool Loose(const UFXSystemComponent* FX)
{
    return !FX->GetOwner() || FX->GetOwner()->IsA<AWorldSettings>();
}

FPawnWireFXBirths::FPawnWireFXBirths() { GUObjectArray.AddUObjectCreateListener(this); }
FPawnWireFXBirths::~FPawnWireFXBirths() { OnUObjectArrayShutdown(); }

void FPawnWireFXBirths::OnUObjectArrayShutdown()
{
    if (Listening) GUObjectArray.RemoveUObjectCreateListener(this);
    Listening=false;
}

void FPawnWireFXBirths::NotifyUObjectCreated(const UObjectBase* Object,int32 Index)
{
    // The object is not constructed yet. Keep its index and look at it on the next tick.
    if (!Object->GetClass() || !Object->GetClass()->IsChildOf(UFXSystemComponent::StaticClass())) return;
    FScopeLock Guard(&Lock);
    if (Fresh.Num()<=4096) Fresh.Add(Index);
    Any=true;
}

void FPawnWireFXBirths::Take(TArray<int32>& Out)
{
    if (!Any) return;
    FScopeLock Guard(&Lock);
    Out=MoveTemp(Fresh);
    Fresh.Reset();
    Any=false;
}

FPawnWireFXState FPawnWireFXState::Read(UFXSystemComponent* FX)
{
    FPawnWireFXState R;
    R.Scale=FX->GetComponentScale();
    R.Socket=FX->GetAttachSocketName();
    R.Parent=FX->GetAttachParent();
    R.Asset=FX->GetFXSystemAsset();
    // A world distance stays correct when the parent or its socket is scaled.
    if (R.Parent.IsValid())
        R.Offset=FVector::Distance(FX->GetComponentLocation(),R.Parent->GetSocketLocation(R.Socket));
    return R;
}

void UPawnWireArtListener::CompletionHook(UFXSystemComponent* FX,bool Add)
{
    // Niagara ends a finished system without the deactivation callback. Keep the module optional.
    if (!FX->GetClass()->GetPathName().Equals(TEXT("/Script/Niagara.NiagaraComponent"))) return;
    auto* P=FindFProperty<FMulticastDelegateProperty>(FX->GetClass(),TEXT("OnSystemFinished"));
    if (!P || !P->SignatureFunction || P->SignatureFunction->NumParms!=1 ||
        !CastField<FObjectProperty>(P->SignatureFunction->ChildProperties)) return;
    FScriptDelegate D;
    D.BindUFunction(this,GET_FUNCTION_NAME_CHECKED(UPawnWireArtListener,Finished));
    void* Address=P->ContainerPtrToValuePtr<void>(FX);
    if (Add) P->AddDelegate(D,FX,Address);
    else P->RemoveDelegate(D,FX,Address);
}

void UPawnWireArtListener::Bind(UFXSystemComponent* FX)
{
    Systems.Add(FX);
    Armed.Add(FPawnWireFXState::Read(FX));
    Armed.Last().Name=FX->GetName();
    CompletionHook(FX,true);
    FX->OnComponentActivated.AddUniqueDynamic(this,&UPawnWireArtListener::Activated);
    FX->OnComponentDeactivated.AddUniqueDynamic(this,&UPawnWireArtListener::Deactivated);
}

void UPawnWireArtListener::Arm(ACharacter* Pawn,AActor* Owner,const FString& Filter)
{
    Subject=Pawn;
    FXOwner=Owner;
    FXFilter=Filter;
    Start=Pawn->GetWorld()->GetTimeSeconds();
    Summary=MakeShared<FJsonObject>();
    Summary->SetNumberField(TEXT("sim_s"),Start);   // Input and shot rows use the same clock.
    Summary->SetStringField(TEXT("owner"),Pawn->GetClass()->GetPathName().Left(256));
    Summary->SetStringField(TEXT("scope"),Owner==Pawn ? TEXT("pawn_at_arm") : TEXT("selected_fx_owner"));
    if (Owner!=Pawn)
    {
        Summary->SetStringField(TEXT("fx_owner"),Owner->GetName().Left(128));
        Summary->SetStringField(TEXT("fx_class"),Owner->GetClass()->GetPathName().Left(256));
    }
    if (!Filter.IsEmpty()) Summary->SetStringField(TEXT("fx_filter"),Filter);
    auto* Mesh=Pawn->GetMesh();
    Anim=Mesh ? Mesh->GetAnimInstance() : nullptr;
    Summary->SetBoolField(TEXT("animation_bound"),Anim.IsValid());
    if (Anim.IsValid())
    {
        TArray<TSharedPtr<FJsonValue>> Playing;
        for (const auto* Instance:Anim->MontageInstances)
        {
            if (!Instance || !Instance->IsValid() || Plays.Num()>=64) continue;
            Plays.Add({Instance->Montage.Get(),Instance->GetInstanceID(),0,false});
            if (Playing.Num()<8)
                Playing.Add(MakeShared<FJsonValueString>(GetNameSafe(Instance->Montage.Get()).Left(128)));
        }
        if (Playing.Num()) Summary->SetArrayField(TEXT("montage_at_arm"),Playing);
        Anim->OnMontageStarted.AddUniqueDynamic(this,&UPawnWireArtListener::Started);
        Anim->OnMontageEnded.AddUniqueDynamic(this,&UPawnWireArtListener::Ended);
    }
    TArray<TSharedPtr<FJsonValue>> Components;
    auto Describe=[&](USceneComponent* C,UObject* Asset)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("component"),C->GetName().Left(128));
        Row->SetStringField(TEXT("asset"),GetPathNameSafe(Asset).Left(256));
        Row->SetStringField(TEXT("parent"),GetNameSafe(C->GetAttachParent()).Left(128));
        Row->SetStringField(TEXT("socket"),C->GetAttachSocketName().ToString().Left(128));
        Row->SetBoolField(TEXT("visible_flag"),C->IsVisible());
        Row->SetStringField(TEXT("scale"),C->GetComponentScale().ToString());
        Components.Add(MakeShared<FJsonValueObject>(Row));
        return Row;
    };
    if (Mesh)
    {
        auto Row=Describe(Mesh,Mesh->GetSkeletalMeshAsset());
        if (Mesh->GetNumMaterials()) Row->SetStringField(TEXT("material_0"),GetPathNameSafe(Mesh->GetMaterial(0)).Left(256));
    }
    int Visits=0;
    for (auto* Component:Owner->GetComponents())
    {
        if (++Visits>8192) { Summary->SetBoolField(TEXT("scan_partial"),true); break; }
        auto* FX=Cast<UFXSystemComponent>(Component);
        if (!Matches(FX)) continue;
        Initial.Add(FX);
        if (Systems.Num()==2) { Summary->SetBoolField(TEXT("more_fx"),true); continue; }
        Bind(FX);
        auto Row=Describe(FX,FX->GetFXSystemAsset());
        Row->SetBoolField(TEXT("active"),FX->IsActive());
        // Already misplaced before any input is still a finding.
        if (Armed.Last().Offset>.5)
            Row->SetNumberField(TEXT("offset_cm"),FMath::RoundToDouble(Armed.Last().Offset*10)/10);
    }
    Summary->SetArrayField(TEXT("components"),Components);
    // Unreal creates and activates no effect without a renderer.
    if (!FApp::CanEverRender()) Summary->SetBoolField(TEXT("no_render"),true);
    LastWatch=Start;
    Births=MakeUnique<FPawnWireFXBirths>();
    // The one full look at the world. A pool may hold unregistered components, so keep those too.
    ForEachObjectOfClass(UFXSystemComponent::StaticClass(),[&](UObject* Object)
    {
        auto* FX=static_cast<UFXSystemComponent*>(Object);
        if (!IsValid(FX) || FX->GetWorld()!=Pawn->GetWorld() || Systems.Contains(FX)) return;
        // Culling switches scenery off and on again. Without this it would read as new effects.
        if (FX->IsRegistered() && !Loose(FX) && !Related(FX)) return;
        if (Candidates.Num()<=4096) Candidates.Add({FX,FX->IsRegistered() && FX->IsActive()});
    });
    Watching=Candidates.Num()<=4096;
    Summary->SetBoolField(TEXT("spawn_watch"),Watching);
}

void UPawnWireArtListener::Watch()
{
    if (!Watching || !Subject.IsValid() || !Subject->GetWorld()) return;
    const double Now=Subject->GetWorld()->GetTimeSeconds();
    const int32 Within=FMath::RoundToInt((Now-LastWatch)*1000);
    LastWatch=Now;
    for (int32 I=0;I<Armed.Num();++I)
    {
        auto& S=Armed[I];
        if (!S.Spawned || S.Done || (Systems[I].IsValid() && Systems[I]->IsRegistered())) continue;
        S.Done=true;
        if (auto Row=Event(TEXT("removed"),S.Name)) Row->SetNumberField(TEXT("n"),S.Count);
    }
    TArray<UFXSystemComponent*,TInlineAllocator<8>> Arrived;
    TArray<int32> Fresh;
    Births->Take(Fresh);
    Fresh.Append(Loading);
    Loading.Reset();
    for (const int32 Index:Fresh)
    {
        auto* Item=GUObjectArray.IndexToObject(Index);
        auto* Object=Item ? static_cast<UObject*>(Item->GetObject()) : nullptr;
        if (!Object) continue;
        if (Item->HasAnyFlags(EInternalObjectFlags_AsyncLoading)) { Loading.Add(Index); continue; }
        auto* FX=Cast<UFXSystemComponent>(Object);
        if (IsValid(FX) && !FX->IsTemplate() && FX->GetWorld()==Subject->GetWorld()) Candidates.Add({FX,false});
    }
    if (Fresh.Num()>4096 || Candidates.Num()>4096)
    {
        Watching=false;
        Births.Reset();
        Summary->SetBoolField(TEXT("spawn_watch"),false);
        return;
    }
    for (int32 I=Candidates.Num()-1;I>=0;--I)
    {
        auto* FX=Candidates[I].FX.Get();
        if (!FX) { Candidates.RemoveAtSwap(I,EAllowShrinking::No); continue; }
        const bool Active=FX->IsActive() && FX->IsRegistered();
        const bool Began=Active && !Candidates[I].Active;
        Candidates[I].Active=Active;
        if (Began && Named(FX)) Arrived.Add(FX);
    }
    // The list is walked backwards, so restore the order in which they were created.
    for (int32 I=Arrived.Num()-1;I>=0;--I)
    {
        auto* FX=Arrived[I];
        Sighted(FX,Within);
        // Its own callbacks report the rest.
        if (Systems.Contains(FX)) Candidates.RemoveAll([FX](const FCandidate& C){ return C.FX.Get()==FX; });
    }
}

void UPawnWireArtListener::Sighted(UFXSystemComponent* FX,int32 WithinMs)
{
    const bool Mine=Related(FX);
    const FString Asset=GetNameSafe(FX->GetFXSystemAsset());
    const int32 N=++Casts.FindOrAdd(Asset);
    Hit(false,FX->GetName(),Asset,N);
    if (Followed[Mine]<4)
    {
        ++Followed[Mine];
        Bind(FX);
        Armed.Last().Spawned=true;
        Armed.Last().Count=N;
    }
    else Summary->SetBoolField(TEXT("more_spawned"),true);
    auto Row=Event(TEXT("first_seen"),FX);
    if (!Row) return;
    Row->SetStringField(TEXT("asset"),GetPathNameSafe(FX->GetFXSystemAsset()).Left(256));
    Row->SetNumberField(TEXT("n"),N);
    Row->SetNumberField(TEXT("within_ms"),WithinMs);
    const auto Now=FPawnWireFXState::Read(FX);
    if (Now.Parent.IsValid())
        Row->SetStringField(TEXT("on"),(Now.Parent->GetName()+TEXT("/")+Now.Socket.ToString()).Left(256));
    if (!Mine)
    {
        // Which cast caused it is unknown, however close it is.
        Row->SetBoolField(TEXT("unattributed"),true);
        Row->SetNumberField(TEXT("cm"),FMath::RoundToDouble(FVector::Distance(FX->GetComponentLocation(),Subject->GetActorLocation())));
        if (FX->GetOwner() && !FX->GetOwner()->IsA<AWorldSettings>())
            Row->SetStringField(TEXT("owner"),FX->GetOwner()->GetClass()->GetName().Left(128));
    }
    auto State=MakeShared<FJsonObject>();
    if (!Now.Scale.Equals(FVector::OneVector,.001))
    {
        TArray<TSharedPtr<FJsonValue>> Scale;
        for (double V:{Now.Scale.X,Now.Scale.Y,Now.Scale.Z})
            Scale.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V*1000)/1000));
        State->SetArrayField(TEXT("scale"),Scale);
    }
    if (Now.Offset>.5) State->SetNumberField(TEXT("offset_cm"),FMath::RoundToDouble(Now.Offset*10)/10);
    if (!FX->IsVisible() || (FX->GetOwner() && !FX->GetOwner()->IsA<AWorldSettings>() && FX->GetOwner()->IsHidden()))
        State->SetBoolField(TEXT("visible"),false);
    if (State->Values.Num()) Row->SetObjectField(TEXT("state"),State);
}

TSharedPtr<FJsonObject> UPawnWireArtListener::Event(const TCHAR* Kind,UObject* Source)
{
    auto Row=Event(Kind,GetNameSafe(Source));
    auto* Montage=Cast<UAnimMontage>(Source);
    if (Row && Montage)
        Row->SetStringField(TEXT("first_sequence"),GetPathNameSafe(Montage->GetFirstAnimReference()).Left(256));
    return Row;
}

TSharedPtr<FJsonObject> UPawnWireArtListener::Event(const TCHAR* Kind,const FString& Source)
{
    if (!Subject.IsValid() || !Subject->GetWorld()) return nullptr;
    if (Events.Num()>=64) { Summary->SetBoolField(TEXT("truncated"),true); return nullptr; }
    auto Row=MakeShared<FJsonObject>();
    Row->SetStringField(TEXT("event"),Kind);
    Row->SetNumberField(TEXT("arm_ms"),FMath::RoundToInt((Subject->GetWorld()->GetTimeSeconds()-Start)*1000));
    Row->SetStringField(TEXT("source"),Source.Left(128));
    Events.Add(MakeShared<FJsonValueObject>(Row));
    return Row;
}

void UPawnWireArtListener::Hit(bool Montage,const FString& Source,const FString& Asset,int32 N)
{
    if (!Subject.IsValid() || !Subject->GetWorld()) return;
    if (Hits.Num()>=256) { Summary->SetBoolField(TEXT("truncated"),true); return; }
    Hits.Add({Montage,Source.Left(128),Asset.Left(128),Subject->GetWorld()->GetTimeSeconds(),N,false});
}

bool UPawnWireArtListener::Take(bool Montage,const FString& Name,FPawnWireArtHit& Out)
{
    for (int32 I=Mark;I<Hits.Num();++I)
    {
        auto& H=Hits[I];
        if (H.Used || H.Montage!=Montage || !(Name.IsEmpty() || H.Source.Contains(Name) || H.Asset.Contains(Name))) continue;
        H.Used=true;
        Out=H;
        return true;
    }
    return false;
}

// A wait that timed out must not read as proof that nothing fired.
FString UPawnWireArtListener::WhyMissing(bool Montage,const FString& Name) const
{
    if (Montage)
        return Anim.IsValid() ? TEXT("no unused montage start matched since the last input")
                              : TEXT("animation was not bound at arm, so montage starts are unknown");
    if (Summary->HasField(TEXT("no_render"))) return TEXT("effects never activate without a renderer, so this does not show a fault");
    if (!Watching) return TEXT("too many effects to watch for new ones, so this does not show that none fired");
    if (Systems.IsEmpty()) return TEXT("no effect was bound at arm and no matching one became active since the last input");
    for (const auto& Ref:Systems)
        if (Ref.IsValid() && (Ref->GetName().Contains(Name) || GetNameSafe(Ref->GetFXSystemAsset()).Contains(Name)))
            return TEXT("no unused activation since the last input on the bound effect");
    return TEXT("no bound effect matches the name and no new one became active since the last input");
}

void UPawnWireArtListener::Started(UAnimMontage* M)
{
    auto Row=Event(TEXT("montage_start"),M);
    ++Starts;
    Hit(true,GetNameSafe(M),M ? GetNameSafe(M->GetFirstAnimReference()) : FString(),Starts);
    if (Row) Row->SetNumberField(TEXT("n"),Starts);
    auto* Now=Anim.IsValid() ? Anim->GetActiveInstanceForMontage(M) : nullptr;
    if (Now && Plays.Num()<64) Plays.Add({M,Now->GetInstanceID(),Starts,false});
}

// The callback names only the asset. The instance that ended has been emptied but not yet deleted,
// while older ones that are still fading keep their asset.
void UPawnWireArtListener::Ended(UAnimMontage* M,bool Interrupted)
{
    auto Row=Event(Interrupted ? TEXT("montage_interrupted") : TEXT("montage_end"),M);
    TArray<int32> Open, Over, Stopped, Deleted;
    for (int32 I=0;I<Plays.Num();++I)
    {
        const auto& P=Plays[I];
        if (P.Ended || P.Montage.Get()!=M) continue;
        Open.Add(I);
        auto* Live=Anim.IsValid() ? Anim->GetMontageInstanceForID(P.Id) : nullptr;
        if (Live && !Live->IsValid()) Over.Add(I);
        else if (!Live || !Live->IsActive()) Stopped.Add(I);
        if (!Live) Deleted.Add(I);
    }
    // A deleted instance was reported in an earlier update. Retire it, even when that report
    // was ambiguous, so that it cannot cloud later endings.
    if (Over.Num()) for (int32 I:Deleted) Plays[I].Ended=true;
    // Without an emptied instance the callback came straight from the stop itself.
    const auto& Pick=Over.Num() ? Over : Open.Num()==1 ? Open : Stopped;
    if (Pick.Num()!=1) { if (Row) Row->SetBoolField(TEXT("ambiguous"),true); return; }
    auto& P=Plays[Pick[0]];
    P.Ended=true;
    if (!Row) return;
    if (P.N) Row->SetNumberField(TEXT("n"),P.N);
    else Row->SetBoolField(TEXT("before_arm"),true);
}

void UPawnWireArtListener::Activated(UActorComponent* C,bool)
{
    auto* FX=Cast<UFXSystemComponent>(C);
    const int32 I=Systems.IndexOfByPredicate([FX](const auto& Ref){ return Ref.Get()==FX; });
    if (I!=INDEX_NONE)    // Even when the event list is full.
    {
        auto& S=Armed[I];
        S.Count=S.Spawned && IsValid(FX) ? ++Casts.FindOrAdd(GetNameSafe(FX->GetFXSystemAsset())) : S.Count+1;
        S.Stopped=S.Done=false;
    }
    if (I!=INDEX_NONE && IsValid(FX))
        Hit(false,FX->GetName(),GetNameSafe(FX->GetFXSystemAsset()),Armed[I].Count);
    auto Row=Event(TEXT("activated"),C);
    if (!Row || I==INDEX_NONE || !IsValid(FX)) return;
    const auto Now=FPawnWireFXState::Read(FX);
    const auto& Old=Armed[I];
    Row->SetNumberField(TEXT("n"),Old.Count);
    // Values at activation. A game can still change them afterwards.
    auto State=MakeShared<FJsonObject>();
    if (!Now.Scale.Equals(Old.Scale,.001))
    {
        TArray<TSharedPtr<FJsonValue>> Scale;
        for (double V:{Now.Scale.X,Now.Scale.Y,Now.Scale.Z})
            Scale.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V*1000)/1000));
        State->SetArrayField(TEXT("scale"),Scale);
    }
    if (FMath::Abs(Now.Offset-Old.Offset)>.5)
        State->SetNumberField(TEXT("offset_cm"),FMath::RoundToDouble(Now.Offset*10)/10);
    if (Now.Socket!=Old.Socket) State->SetStringField(TEXT("socket"),Now.Socket.ToString().Left(128));
    if (Now.Parent!=Old.Parent) State->SetStringField(TEXT("parent"),GetNameSafe(Now.Parent.Get()).Left(128));
    if (Now.Asset!=Old.Asset) State->SetStringField(TEXT("asset"),GetPathNameSafe(Now.Asset.Get()).Left(256));
    // An active effect that nobody can see is a finding, even if it was hidden at arming.
    if (!FX->IsVisible() || (FX->GetOwner() && FX->GetOwner()->IsHidden()))
        State->SetBoolField(TEXT("visible"),false);
    if (State->Values.Num()) Row->SetObjectField(TEXT("state"),State);
}

// A game may call Deactivate every frame. Those rows would crowd out the completions that follow.
void UPawnWireArtListener::Deactivated(UActorComponent* C)
{
    const int32 I=Systems.IndexOfByPredicate([C](const auto& Ref){ return Ref.Get()==C; });
    if (I==INDEX_NONE) { Event(TEXT("deactivated"),C); return; }
    auto& S=Armed[I];
    if (S.Stopped) { if (S.StopRow) S.StopRow->SetNumberField(TEXT("repeats"),++S.Repeats); return; }
    S.Stopped=true;
    S.Repeats=0;
    S.StopRow=Event(TEXT("deactivated"),C);
}

void UPawnWireArtListener::Finished(UObject* Component)
{
    auto Row=Event(TEXT("completed"),Component);
    const int32 I=Systems.IndexOfByPredicate([Component](const auto& Ref){ return Ref.Get()==Component; });
    if (I!=INDEX_NONE) Armed[I].Done=true;
    if (Row && I!=INDEX_NONE && Armed[I].Count) Row->SetNumberField(TEXT("n"),Armed[I].Count);
}

void UPawnWireArtListener::FrameBounds(const TSharedPtr<FJsonObject>& Row) const
{
    auto* PC=Subject.IsValid() ? Cast<APlayerController>(Subject->GetController()) : nullptr;
    auto* Local=PC ? PC->GetLocalPlayer() : nullptr;
    auto* View=Local ? Subject->GetWorld()->GetGameViewport() : nullptr;
    FSceneViewProjectionData Projection;
    if (!View || !View->Viewport || !Local->GetProjectionData(View->Viewport,Projection)) return;
    const FMatrix Matrix=Projection.ComputeViewProjectionMatrix();
    // A constrained camera draws into part of the viewport, and a shot holds all of it.
    const FIntRect Rect=Projection.GetConstrainedViewRect();
    const FIntPoint Size=View->Viewport->GetSizeXY();
    if (Size.GetMin()<=0) return;
    auto Box=[&](const FBoxSphereBounds& Bounds)
    {
        TArray<TSharedPtr<FJsonValue>> Out;
        const FBox2D B=PawnWire::ProjectBounds(Matrix,Bounds);
        if (!B.bIsValid || B.GetArea()<=0) return Out;
        for (double V:{(Rect.Min.X+B.Min.X*Rect.Width())/Size.X,(Rect.Min.Y+B.Min.Y*Rect.Height())/Size.Y,
                       (Rect.Min.X+B.Max.X*Rect.Width())/Size.X,(Rect.Min.Y+B.Max.Y*Rect.Height())/Size.Y})
            Out.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(V*1000)/1000));
        return Out;
    };
    if (auto* Mesh=Subject->GetMesh())
    {
        const auto Player=Box(Mesh->Bounds);
        if (Player.Num()) Row->SetArrayField(TEXT("subject_bounds"),Player);
    }
    TArray<TSharedPtr<FJsonValue>> Effects;
    for (int32 I=0;I<Systems.Num();++I)
    {
        const auto& FX=Systems[I];
        if (!FX.IsValid() || !FX->IsActive()) continue;
        // An unrelated effect elsewhere must not widen the crop, unless the agent named it.
        if (Armed[I].Spawned && FXFilter.IsEmpty() && !Related(FX.Get())) continue;
        const auto One=Box(FX->Bounds);
        if (One.Num()) Effects.Add(MakeShared<FJsonValueArray>(One));
    }
    if (Effects.Num()) Row->SetArrayField(TEXT("fx_bounds"),Effects);
}

void UPawnWireArtListener::Close(const TSharedPtr<FJsonObject>& Receipt)
{
    if (Receipt) Watch();
    Births.Reset();
    if (Anim.IsValid())
    {
        Anim->OnMontageStarted.RemoveAll(this);
        Anim->OnMontageEnded.RemoveAll(this);
    }
    if (!Subject.IsValid() || !Subject->GetMesh() || Subject->GetMesh()->GetAnimInstance()!=Anim.Get() || Anim.IsStale())
        Summary->SetBoolField(TEXT("binding_lost"),true);
    if (!FXOwner.IsValid() || !Subject.IsValid() || FXOwner->GetWorld()!=Subject->GetWorld())
        Summary->SetBoolField(TEXT("binding_lost"),true);
    else if (Receipt && !Summary->HasField(TEXT("scan_partial")))
    {
        // A component created during input may have already activated before it could be bound.
        int Visits=0;
        TArray<TSharedPtr<FJsonValue>> NewSystems;
        for (auto* Component:FXOwner->GetComponents())
        {
            if (++Visits>8192) { Summary->SetBoolField(TEXT("scan_partial"),true); break; }
            auto* FX=Cast<UFXSystemComponent>(Component);
            if (!Matches(FX) || Initial.Contains(FX) || (Watching && FX->IsActive())) continue;
            if (NewSystems.Num()==2) { Summary->SetBoolField(TEXT("more_at_close"),true); break; }
            auto Row=MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("component"),FX->GetName().Left(128));
            Row->SetStringField(TEXT("asset"),GetPathNameSafe(FX->GetFXSystemAsset()).Left(256));
            Row->SetBoolField(TEXT("active"),FX->IsActive());
            NewSystems.Add(MakeShared<FJsonValueObject>(Row));
        }
        if (NewSystems.Num()) Summary->SetArrayField(TEXT("first_seen_at_close"),NewSystems);
    }
    for (int32 I=0;I<Systems.Num();++I)
    {
        const auto FX=Systems[I];
        if (!Armed[I].Spawned && (!FX.IsValid() || !Matches(FX.Get())))
            Summary->SetBoolField(TEXT("binding_lost"),true);
        if (!FX.IsValid()) continue;
        CompletionHook(FX.Get(),false);
        FX->OnComponentActivated.RemoveAll(this);
        FX->OnComponentDeactivated.RemoveAll(this);
    }
    Summary->SetArrayField(TEXT("events"),Events);
    if (Receipt) Receipt->SetObjectField(TEXT("art"),Summary);
}
