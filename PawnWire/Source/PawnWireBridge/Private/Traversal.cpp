// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "Traversal.h"
#include "StatePath.h"
#include "NavigationSystem.h"
#include "NavigationPath.h"
#include "WireObservation.h"
#include "WireInspection.h"
#include "Engine/Level.h"
#include "Camera/PlayerCameraManager.h"
#include "Engine/GameViewportClient.h"
#include "GenericPlatform/GenericPlatformInputDeviceMapper.h"
#include "InputKeyEventArgs.h"
#include "Components/PrimitiveComponent.h"
#include "Components/MeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "PhysicsEngine/BodyInstance.h"

namespace PawnWire
{
static bool Option(const FObject& Q, const TCHAR* Key, double& Value, double Min, double Max)
{
    return !Q->HasField(Key) || (Q->HasTypedField<EJson::Number>(Key) &&
        Q->TryGetNumberField(Key,Value) && Value >= Min && Value <= Max);
}

AActor* FLiveReads::Resolve(const FString& Id) const
{
    for (const auto& A : Actors)
        if (A.Id == Id && A.Actor.IsValid() && !A.Actor->IsActorBeingDestroyed()) return A.Actor.Get();
    return nullptr;
}

FVector SearchOrigin(const APlayerController* PC,bool& FromCamera)
{
    const APawn* Body=PC->GetPawn();
    FromCamera=!Body;
    if (Body) return Body->GetActorLocation();
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    return Eye;
}

bool ActorsNear(const APlayerController* PC,const FVector& From,double Radius,const FString& Class,
    TFunctionRef<void(AActor*,double)> Found)
{
    int Budget = 8192;
    const APawn* Body = PC->GetPawn();
    for (auto* Level : PC->GetWorld()->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A : Level->Actors)
        {
            if (--Budget < 0) return false;
            if (!IsValid(A) || A == Body || !A->GetRootComponent() || A->IsActorBeingDestroyed() ||
                A->IsA<AController>() || A->IsA<APlayerCameraManager>()) continue;
            const double D = FVector::Dist(From,A->GetActorLocation());
            if (D > Radius || (!Class.IsEmpty() && !A->GetClass()->GetName().Contains(Class))) continue;
            Found(A,D);
        }
    }
    return true;
}

FObject FLiveReads::Nearby(const FObject& Q, APlayerController* PC)
{
    double Radius = 1000, Limit = 5;
    FString Filter = Field(Q,TEXT("class"));
    const TCHAR* Allowed=!Option(Q,TEXT("limit"),Limit,1,15) || Limit!=int32(Limit) ? TEXT("limit takes a whole number from 1 to 15") :
        !Option(Q,TEXT("cm"),Radius,1,100000) ? TEXT("cm takes a distance from 1 to 100000") :
        Filter.Len()>128 ? TEXT("class takes up to 128 characters") : nullptr;
    if (Allowed)
    {
        auto Refused=Status(TEXT("invalid_search"));
        Refused->SetStringField(TEXT("reason"),Allowed);
        return Refused;
    }
    struct FFound { AActor* Actor; double Distance; };
    TArray<FFound> Found;
    bool FromCamera=false;
    const FVector Pos = SearchOrigin(PC,FromCamera);
    const bool Complete = ActorsNear(PC,Pos,Radius,Filter,[&](AActor* A,double D)
    {
        int I = 0;
        while (I < Found.Num() && Found[I].Distance <= D) ++I;
        if (I <= Limit) Found.Insert(FFound{A,D},I);
        if (Found.Num()>Limit+1) Found.Pop();
    });
    auto R = Status(TEXT("ok"));
    FValues Rows;
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    // Refresh existing handles before evicting old ones from a full cache.
    for (const auto& Item : Found)
    {
        const int32 Index=Actors.IndexOfByPredicate([&](const FRef& X){return X.Actor.Get()==Item.Actor;});
        if (Index!=INDEX_NONE)
        {
            auto Ref=MoveTemp(Actors[Index]);
            Actors.RemoveAt(Index);
            Actors.Add(MoveTemp(Ref));
        }
    }
    for (const auto& Item : Found)
    {
        if (Rows.Num() >= Limit) break;
        auto A = Item.Actor;
        auto* Ref = Actors.FindByPredicate([A](const FRef& X){ return X.Actor.Get()==A; });
        if (!Ref)
        {
            if (Actors.Num()==128) Actors.RemoveAt(0);
            Ref = &Actors.Add_GetRef({LiveId(TEXT("t")),A});
        }
        auto Row = MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("handle"),Ref->Id);
        Row->SetStringField(TEXT("name"),A->GetName().Left(128));
        Row->SetStringField(TEXT("class"),A->GetClass()->GetName().Left(128));
        Row->SetNumberField(TEXT("cm"),FMath::RoundToInt(Item.Distance));
        Row->SetNumberField(TEXT("yaw"),FMath::RoundToInt(((A->GetActorLocation()-Eye).Rotation()-View).GetNormalized().Yaw));
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("actors"),Rows);
    R->SetBoolField(TEXT("truncated"),!Complete || Found.Num()>Limit);
    if (FromCamera) R->SetStringField(TEXT("origin"),TEXT("camera"));
    return R;
}

FObject FLiveReads::Instances(const FObject& Q, APlayerController* PC)
{
    double Radius=0, Limit=8;
    if (!Option(Q,TEXT("limit"),Limit,1,64) || Limit!=int32(Limit) || !Option(Q,TEXT("cm"),Radius,1,100000))
        return Status(TEXT("invalid_search"));
    UMeshComponent* Mesh=nullptr;
    auto Selected=SelectMesh(Q,PC,Mesh);
    if (!Mesh) return Selected;
    const auto* Instanced=Cast<UInstancedStaticMeshComponent>(Mesh);
    if (!Instanced) return Status(TEXT("not_instanced"));
    bool FromCamera=false;
    const FVector From=SearchOrigin(PC,FromCamera);
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    struct FFound { int32 Index; double Distance; FVector At; };
    TArray<FFound> Found;
    const int32 Total=Instanced->GetInstanceCount();
    for (int32 I=0; I<FMath::Min(Total,100000); ++I)
    {
        FTransform At;
        if (!Instanced->GetInstanceTransform(I,At,true)) continue;
        const double D=FVector::Dist(From,At.GetLocation());
        if (Radius<=0 || D<=Radius) Found.Add({I,D,At.GetLocation()});
    }
    Found.Sort([](const FFound& A,const FFound& B){ return A.Distance<B.Distance; });
    FValues Rows;
    for (int32 I=0; I<FMath::Min(Found.Num(),int32(Limit)); ++I)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetNumberField(TEXT("index"),Found[I].Index);
        Row->SetNumberField(TEXT("cm"),FMath::RoundToInt(Found[I].Distance));
        FSample::Vector(Row,TEXT("pos"),FVector(FMath::RoundToDouble(Found[I].At.X),
            FMath::RoundToDouble(Found[I].At.Y),FMath::RoundToDouble(Found[I].At.Z)));
        Row->SetNumberField(TEXT("yaw"),FMath::RoundToInt(((Found[I].At-Eye).Rotation()-View).GetNormalized().Yaw));
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    auto R=Status(TEXT("ok"));
    R->SetNumberField(TEXT("total"),Total);
    R->SetBoolField(TEXT("truncated"),Found.Num()>Rows.Num() || Total>100000);
    R->SetArrayField(TEXT("instances"),Rows);
    if (FromCamera) R->SetStringField(TEXT("origin"),TEXT("camera"));
    return R;
}

FObject FLiveReads::Near(const FObject& Q,APlayerController* PC,const FString& Match,bool All)
{
    constexpr int32 MaxRows=40, MaxPerActor=12;    // What one reply holds.
    const double Start=FPlatformTime::Seconds();
    double Radius=1000;
    const FString Class=Field(Q,TEXT("class"));
    if (!Option(Q,TEXT("cm"),Radius,1,100000) || Class.Len()>128) return Status(TEXT("invalid_search"));
    bool FromCamera=false;
    const FVector From=SearchOrigin(PC,FromCamera);
    APawn* Body=PC->GetPawn();
    struct FFound { AActor* Actor; double Distance; };
    TArray<FFound> Found;
    if (IsValid(Body) && !Body->IsActorBeingDestroyed() && (Class.IsEmpty() || Body->GetClass()->GetName().Contains(Class)))
        Found.Add({Body,0});
    const bool Complete=ActorsNear(PC,From,Radius,Class,[&](AActor* A,double D){ Found.Add({A,D}); });
    Found.StableSort([](const FFound& A,const FFound& B){ return A.Distance<B.Distance; });    // The pawn stays first.
    TArray<UObject*> Objects;
    for (const FFound& Item:Found) Objects.Add(Item.Actor);
    TArray<FStateMatches> Matches=SearchState(Match,Objects,Start+MaxSearchSeconds);
    const int32 Others=All ? 0 : PreferWords(Matches);

    // Which actors are listed, and how much of each. Only they get a handle.
    TArray<TPair<int32,int32>> Shown;
    int32 Rows=0, More=0;
    bool Truncated=!Complete || Matches.Num()<Found.Num();
    for (int32 I=0; I<Matches.Num(); ++I)
    {
        Truncated|=Matches[I].Truncated;
        const int32 Total=Matches[I].Rows.Num()+Matches[I].References.Num();
        const int32 Take=FMath::Min3(Total,MaxPerActor,MaxRows-Rows);
        if (Take) Shown.Emplace(I,Take);
        else if (Total) ++More;
        Truncated|=Take<Total;
        Rows+=Take;
    }
    // Refresh the handles there are before new ones push the oldest out.
    for (const auto& Item:Shown)
    {
        AActor* A=Found[Item.Key].Actor;
        if (Actors.ContainsByPredicate([A](const FRef& X){ return X.Actor.Get()==A; })) RememberActor(A);
    }
    FValues Listed;
    for (const auto& Item:Shown)
    {
        AActor* A=Found[Item.Key].Actor;
        const FStateMatches& One=Matches[Item.Key];
        const FString Subject=A==Body ? FString(TEXT("pawn")) : RememberActor(A);
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("handle"),Subject);
        Row->SetStringField(TEXT("name"),A->GetName().Left(128));
        Row->SetStringField(TEXT("class"),A->GetClass()->GetName().Left(128));
        if (A!=Body) Row->SetNumberField(TEXT("cm"),FMath::RoundToInt(Found[Item.Key].Distance));
        FValues Values, References;
        for (int32 I=0; I<FMath::Min(Item.Value,One.Rows.Num()); ++I) Values.Add(MatchRow(One.Rows[I],Subject));
        for (int32 I=0; I<FMath::Min(Item.Value-Values.Num(),One.References.Num()); ++I)
            References.Add(MatchRow(One.References[I],Subject));
        Row->SetArrayField(TEXT("rows"),Values);
        if (References.Num()) Row->SetArrayField(TEXT("references"),References);
        if (const int32 Left=One.Rows.Num()+One.References.Num()-Item.Value)
            Row->SetNumberField(TEXT("left_out"),Left);
        Listed.Add(MakeShared<FJsonValueObject>(Row));
    }
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("subject"),TEXT("near"));
    R->SetNumberField(TEXT("searched"),Matches.Num());
    R->SetNumberField(TEXT("in_range"),Found.Num());
    R->SetBoolField(TEXT("truncated"),Truncated);
    R->SetArrayField(TEXT("actors"),Listed);
    if (Others) R->SetNumberField(TEXT("other_matches"),Others);
    if (More) R->SetNumberField(TEXT("more_actors"),More);
    // Time can only run out inside the last actor searched. Name it, so that it can be searched on its own.
    if (Matches.Num() && Matches.Last().Truncated)
        R->SetStringField(TEXT("partly_searched"),Found[Matches.Num()-1].Actor->GetName().Left(128));
    if (FromCamera) R->SetStringField(TEXT("origin"),TEXT("camera"));
    R->SetNumberField(TEXT("search_ms"),FMath::RoundToDouble((FPlatformTime::Seconds()-Start)*1e5)/100);
    return R;
}

FObject FLiveReads::Object(const FString& Id)
{
    auto* A = Resolve(Id);
    if (!A) return MissingInspectionActor(Id);
    auto R = InspectObject(A);
    R->SetStringField(TEXT("status"),TEXT("ok"));
    FSample::Vector(R,TEXT("velocity"),A->GetVelocity());
    FValues Parts;
    for (auto* C : A->GetComponents())
    {
        if (auto* P = Cast<UPrimitiveComponent>(C))
        {
            if (Parts.Num()==8) { R->SetBoolField(TEXT("truncated"),true); break; }
            Parts.Add(MakeShared<FJsonValueObject>(InspectObject(P)));
        }
    }
    R->SetArrayField(TEXT("components"),Parts);
    return R;
}

void FLiveReads::Delta(const FObject& Q, const FObject& R, const FString& Fields)
{
    const auto Since = Field(Q,TEXT("since"));
    auto Copy = MakeShared<FJsonObject>();
    Copy->Values = R->Values;
    if (!Since.IsEmpty())
    {
        auto* Prior = Baselines.FindByPredicate([&](const auto& B){return B.Id==Since && B.Fields==Fields;});
        if (!Prior) R->SetBoolField(TEXT("resync"),true);
        else for (const auto& Pair : Copy->Values)
        {
            auto Old = Prior->Data->TryGetField(Pair.Key);
            if (Pair.Key!=TEXT("status") && Pair.Key!=TEXT("target") && Pair.Key!=TEXT("world") &&
                Pair.Key!=TEXT("source") && Pair.Key!=TEXT("quality") && Old &&
                FJsonValue::CompareEqual(*Old,*Pair.Value)) R->RemoveField(Pair.Key);
        }
    }
    if (Baselines.Num()==16) Baselines.RemoveAt(0);
    auto Id = TEXT("c")+Token().Left(16);
    Baselines.Add({Id,Fields,Copy});
    R->SetStringField(TEXT("cursor"),Id);
}

FString FTraversal::Prepare(const FObject& Q, const FLiveReads& Reads, const FCatalog& Catalog, bool PendingWatch, ACharacter* Pawn)
{
    auto Bind = [&](const TCHAR* Key, auto& Out, EInputActionValueType Type)
    {
        const auto Id = Field(Q,Key);
        for (const auto& B : Catalog.Actions)
            if (B.Handle==Id && B.Type==Type && B.Asset.IsValid()) { Out=B.Asset; return true; }
        return false;
    };
    double Count = 1;
    if (!Option(Q,TEXT("ticks"),Count,1,300) || Count!=int32(Count)) return TEXT("invalid_ticks");
    Hold = int32(Count);
    const bool KeyOnly = Field(Q,TEXT("test"))==TEXT("key");
    if (Q->HasField(TEXT("hold_s")) && !Option(Q,TEXT("hold_s"),HoldSeconds,.01,5)) return TEXT("invalid_hold");
    auto Digital = [](const FString& Name, FKey& Key) -> FString
    {
        if (Name.IsEmpty() || Name.Len()>64) return TEXT("invalid_key");
        Key = FKey(FName(*Name,FNAME_Find));
        if (!Key.IsValid() || Key.IsAnalog() || Key.IsGamepadKey() || Key.IsModifierKey() ||
            Key==EKeys::Escape || Key==EKeys::Tilde || Key==EKeys::AnyKey ||
            (Key.ToString().StartsWith(TEXT("F")) && Key.ToString().Mid(1).IsNumeric())) return TEXT("unsupported_key");
        return {};
    };
    if (Q->HasField(TEXT("modifiers")))
    {
        const FValues* List=nullptr;
        if (!KeyOnly || !Q->TryGetArrayField(TEXT("modifiers"),List) || List->Num()>3) return TEXT("invalid_modifiers");
        for (const auto& V:*List)
        {
            FString Name;
            if (!V->TryGetString(Name)) return TEXT("invalid_modifiers");
            FOverlay O;
            O.Key=FKey(FName(*Name,FNAME_Find));
            O.End=MAX_int32;    // Down before the key and up after it.
            if (!O.Key.IsValid() || !O.Key.IsModifierKey() || O.Key==EKeys::LeftCommand || O.Key==EKeys::RightCommand)
                return TEXT("invalid_modifiers");
            Overlays.Add(O);
            Chord=true;
        }
    }
    if(Q->HasField(TEXT("overlay")))
    {
        const FValues* List=nullptr;
        if(!KeyOnly || HoldSeconds>0 || !Q->TryGetArrayField(TEXT("overlay"),List) || List->Num()>16)
            return TEXT("invalid_overlay");
        for(const auto& V:*List)
        {
            if(V->Type!=EJson::Object) return TEXT("invalid_overlay");
            auto Item=V->AsObject();
            int32 Start,Length;
            if(!Item->TryGetNumberField(TEXT("start"),Start) || !Item->TryGetNumberField(TEXT("ticks"),Length) ||
                Start<0 || Start>=Hold || Length<1 || Length>Hold-Start) return TEXT("invalid_overlay");
            FOverlay O; O.Start=Start; O.End=Start+Length;
            const FString Name=Field(Item,TEXT("key"));
            if(Item->HasField(TEXT("action")))
            {
                for(const auto& B:Catalog.Actions)
                    if(B.Handle==Field(Item,TEXT("action")) && B.Asset.IsValid() && B.Type==EInputActionValueType::Axis2D)
                        O.Action=B.Asset;
                if(!O.Action.IsValid() || !Name.IsEmpty() || !Option(Item,TEXT("x"),O.Value.X,-1,1)
                    || !Option(Item,TEXT("y"),O.Value.Y,-1,1))return TEXT("invalid_overlay_action");
            }
            else
            {
                if(Name==TEXT("LeftShift")) O.Key=EKeys::LeftShift;
                else if(!Digital(Name,O.Key).IsEmpty()) return TEXT("unsupported_key");
                if(O.Key==FKey(FName(*Field(Q,TEXT("key")),FNAME_Find))) return TEXT("binding_conflict");
            }
            for(const auto& Other:Overlays)
                if(Other.Key==O.Key && Other.Action==O.Action && Start<Other.End && O.End>Other.Start)
                    return TEXT("binding_conflict");
            Overlays.Add(O);
        }
    }
    if (Q->HasField(TEXT("jump_key")))
    {
        if (KeyOnly || Q->HasField(TEXT("jump"))) return TEXT("binding_conflict");
        auto Error=Digital(Field(Q,TEXT("jump_key")),JumpButton);
        if (!Error.IsEmpty()) return Error;
    }
    if (KeyOnly && Q->HasField(TEXT("dx")))
    {
        if (!Option(Q,TEXT("dx"),Mouse.X,-200,200) || !Option(Q,TEXT("dy"),Mouse.Y,-200,200) ||
            (Mouse.IsNearlyZero() && !Q->HasField(TEXT("stroke")))) return TEXT("invalid_mouse");
        const FValues* Deltas=nullptr;
        if (Q->HasField(TEXT("stroke")))
        {
            if (!Q->TryGetArrayField(TEXT("stroke"),Deltas) || Deltas->Num()!=Hold*2) return TEXT("invalid_stroke");
            for (int I=0; I<Hold; ++I)
            {
                FVector2D D;
                for (int K=0; K<2; ++K)
                {
                    const auto& V=(*Deltas)[2*I+K];
                    if (V->Type!=EJson::Number || !V->TryGetNumber(D[K]) || !(FMath::Abs(D[K])<=200)) return TEXT("invalid_stroke");
                }

                Stroke.Add(D);
            }
        }
        if (!Stroke.IsEmpty() && !Stroke.ContainsByPredicate([](const FVector2D& V){return !V.IsNearlyZero();}))
            return TEXT("invalid_stroke");
        if (!Q->HasField(TEXT("key"))) { Phase=EPhase::Use; return {}; }
    }
    if (Q->HasField(TEXT("key")) || KeyOnly)
    {
        if (Q->HasField(TEXT("use"))) return TEXT("binding_conflict");
        // Escape opens most pause menus. Only a plain key may send it, and Send keeps it from the editor.
        if (KeyOnly && !Q->HasField(TEXT("dx")) && FKey(FName(*Field(Q,TEXT("key")),FNAME_Find))==EKeys::Escape)
            Button=EKeys::Escape;
        else if (const FKey Modifier=FKey(FName(*Field(Q,TEXT("key")),FNAME_Find)); KeyOnly && Q->HasField(TEXT("overlay")) &&
                 (Modifier==EKeys::LeftShift || Modifier==EKeys::LeftControl || Modifier==EKeys::LeftAlt))
        { Button=Modifier; Chord=true; }    // A modifier held under other keys, hidden from the editor as a chord is.
        else if (auto Error=Digital(Field(Q,TEXT("key")),Button); !Error.IsEmpty()) return Error;
        if (KeyOnly)
        {
            if (Q->HasField(TEXT("shift")) || Q->HasField(TEXT("flag")) || Q->HasField(TEXT("actor")))
                return TEXT("invalid_outcome");
            Phase=EPhase::Use;
            return {};
        }
    }
    if (Q->HasField(TEXT("require_hit")) && !Q->TryGetBoolField(TEXT("require_hit"),RequireHit))
        return TEXT("invalid_goal");
    if (Q->HasField(TEXT("guard_aim")) && !Q->TryGetBoolField(TEXT("guard_aim"),GuardAim))
        return TEXT("invalid_goal");
    const FString TargetId=Field(Q,TEXT("actor"));
    // Restoring a saved orientation does not aim at the watched mesh.
    if (Field(Q,TEXT("view"))==TEXT("restore") && (Q->HasField(TEXT("use")) ||
        Q->HasField(TEXT("key")) || Q->HasField(TEXT("jump")) || Q->HasField(TEXT("jump_key"))))
        return TEXT("invalid_goal");
    Goal=Reads.Resolve(TargetId);
    if (TargetId==TEXT("@view"))
    {
        double ViewRange=0;
        if (!Pawn || Field(Q,TEXT("view"))!=TEXT("restore") ||
            Q->HasField(TEXT("pitch_deg")) || Q->HasField(TEXT("fill")) ||
            !Q->TryGetNumberField(TEXT("range"),ViewRange) || ViewRange!=0) return TEXT("invalid_goal");
        Goal=Pawn;
    }
    for (const auto& Ref:Reads.Meshes)
        if (Ref.Id==TargetId && Ref.Mesh.IsValid() && Ref.Mesh->GetOwner()==Ref.Owner.Get())
        {
            AimMesh=Ref.Mesh;
            Goal=Ref.Owner;
            break;
        }
    if (TargetId==TEXT("@point"))
    {
        const FValues* XYZ=nullptr;
        if (!Q->TryGetArrayField(TEXT("at"),XYZ) || XYZ->Num()!=3) return TEXT("invalid_point");
        FVector V;
        for (int I=0; I<3; ++I)
        {
            double N=0;
            if (!(*XYZ)[I]->TryGetNumber(N) || !(FMath::Abs(N)<1e9)) return TEXT("invalid_point");
            V[I]=N;
        }
        for (const TCHAR* Other:{TEXT("key"),TEXT("use"),TEXT("jump"),TEXT("jump_key"),TEXT("fill"),TEXT("flag"),
            TEXT("require_hit"),TEXT("instance")})
            if (Q->HasField(Other)) return TEXT("invalid_goal");
        Place=V;
    }
    const bool Deferred=PendingWatch && TargetId==TEXT("@watch");
    if (TargetId==TEXT("@watch"))
    {
        // Preflight still checks the bindings and options. Execution resolves the actual watch.
        if (!Deferred)
        {
            if (Reads.Watch.Id.IsEmpty() || Reads.Watch.Id!=Field(Q,TEXT("watch"))) return TEXT("stale_watch");
            AimMesh=Reads.Watch.Mesh;
            Goal=Reads.Watch.Owner;
        }
        Anchor=Field(Q,TEXT("point"));
        if (Anchor==TEXT("occupied"))
        {
            RequireHit=true;
            if (Q->HasField(TEXT("instance"))) return TEXT("invalid_goal");
        }
        Q->TryGetBoolField(TEXT("avoid_pawn"),AvoidPawn);
        Q->TryGetBoolField(TEXT("avoid_hud"),AvoidHud);
        Q->TryGetBoolField(TEXT("look_only"),LookOnly);
        if (!Option(Q,TEXT("margin"),Margin,0,.4)) return TEXT("invalid_margin");
        if (Q->HasField(TEXT("fill")) && !Option(Q,TEXT("fill"),Fill,.05,.9)) return TEXT("invalid_fill");
    }
    if (Q->HasField(TEXT("pitch_deg")))
    {
        double V=0;
        if (!Option(Q,TEXT("pitch_deg"),V,-89.,89.)) return TEXT("invalid_pitch");
        PitchDegrees=V;
    }
    if (!Deferred && !Place && !Goal.IsValid()) return TEXT("stale_actor");
    if (Q->HasField(TEXT("instance_at")))
    {
        const FValues* XYZ=nullptr;
        if (Place || Q->HasField(TEXT("instance")) || !Anchor.IsEmpty() ||
            !Q->TryGetArrayField(TEXT("instance_at"),XYZ) || XYZ->Num()!=3) return TEXT("invalid_instance");
        FVector V;
        for (int I=0; I<3; ++I)
            if (!(*XYZ)[I]->TryGetNumber(V[I]) || !(FMath::Abs(V[I])<1e9)) return TEXT("invalid_instance");
        InstanceAt=V;
    }
    if (Q->HasField(TEXT("instance")))
    {
        if (!Q->TryGetNumberField(TEXT("instance"),Instance) || Instance<0) return TEXT("invalid_instance");
        if (!Deferred)
        {
            const auto* Instanced=Cast<UInstancedStaticMeshComponent>(AimMesh.Get());
            if (!Instanced) return TEXT("not_instanced");
            if (Instance>=Instanced->GetInstanceCount()) return TEXT("stale_instance");
        }
    }
    if (!Option(Q,TEXT("range"),Range,0,100000) || !Option(Q,TEXT("degrees"),Tolerance,.1,15) ||
        !Option(Q,TEXT("pitch"),PitchSign,-1,1) || FMath::Abs(PitchSign)!=1 ||
        !Option(Q,TEXT("offset"),Offset,-5000,5000) || !Option(Q,TEXT("shift"),Shift,0,100000))
        return TEXT("invalid_goal");
    if (Q->HasField(TEXT("nav")) && (!Q->TryGetBoolField(TEXT("nav"),Navigate) || Range<=0))
        return TEXT("invalid_navigation");
    if (LookOnly && (!Fill || Range>0 || JumpButton.IsValid() || Q->HasField(TEXT("jump"))))
        return TEXT("invalid_goal");
    if (!Bind(TEXT("look"),Look,EInputActionValueType::Axis2D) ||
        (((Fill>0 && !LookOnly) || Range>0 || JumpButton.IsValid() || Q->HasField(TEXT("jump"))) && !Bind(TEXT("move"),Move,EInputActionValueType::Axis2D)) ||
        (Q->HasField(TEXT("jump")) && !Bind(TEXT("jump"),Jump,EInputActionValueType::Boolean)) ||
        (Q->HasField(TEXT("use")) && !Bind(TEXT("use"),Use,EInputActionValueType::Boolean)))
        return TEXT("invalid_binding");
    if (Move==Look || (Jump.IsValid() && Jump==Use)) return TEXT("binding_conflict");
    Flag=Field(Q,TEXT("flag"));
    if (Q->HasField(TEXT("flag")) && !Q->HasTypedField<EJson::String>(TEXT("flag"))) return TEXT("invalid_outcome");
    if (!Deferred && !Flag.IsEmpty() && !InspectObject(Goal.Get())->HasTypedField<EJson::Boolean>(Flag))
        return TEXT("unknown_flag");
    if ((Shift>0 && !Flag.IsEmpty()) || ((Shift>0 || !Flag.IsEmpty()) && !Button.IsValid() && !Use.IsValid()))
        return TEXT("invalid_outcome");
    return {};
}

bool FTraversal::SendOverlay(FOverlay& Item,bool Down)
{
    auto* V=Route.Get();
    if(!V || !V->Viewport) return false;
    Item.Down=Down;
    Item.Observed=false;
    if(OnInput) OnInput();
#if WITH_EDITOR
    TOptional<FOnGameViewportInputKey> Editor;
    if (Chord)
    {
        Editor=V->OnGameViewportInputKey();
        V->OnGameViewportInputKey().Unbind();
    }
#endif
    V->InputKey(FInputKeyEventArgs(V->Viewport,IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(),
        Item.Key,Down?IE_Pressed:IE_Released,Down?1.f:0.f,false,FPlatformTime::Cycles64()));
#if WITH_EDITOR
    if (Editor.IsSet()) V->OnGameViewportInputKey()=Editor.GetValue();
#endif
    return Item.Observed;
}
void FTraversal::ReleaseOverlays()
{
    for(auto& Item:Overlays)
        if(Item.Down && !SendOverlay(Item,false))Result->SetBoolField(TEXT("release_unavailable"),true);
}

void FTraversal::Send(bool Down, bool Jumping)
{
    auto* V = Route.Get();
    Result->SetStringField(Jumping ? TEXT("jump_key") : TEXT("key"),(Jumping ? JumpButton : Button).ToString());
    TGuardValue<bool> Dispatch(Sending,true);
    if (Jumping) JumpHeld=Down;
    else Held=Down;
    if (!V || !V->Viewport)
    {
        Result->SetBoolField(TEXT("route_unavailable"),true);
        if(!Down) Result->SetBoolField(TEXT("release_unavailable"),true);
        return;
    }
    if (OnInput) OnInput();
#if WITH_EDITOR
    // The viewport first offers every key to the editor, where Escape is Stop. Withhold this one from it.
    TOptional<FOnGameViewportInputKey> Editor;
    if (!Jumping && (Button==EKeys::Escape || Chord))
    {
        Editor=V->OnGameViewportInputKey();
        V->OnGameViewportInputKey().Unbind();
    }
#endif
    const bool Handled=V->InputKey(FInputKeyEventArgs(V->Viewport,
        IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(), Jumping ? JumpButton : Button, Down ? IE_Pressed : IE_Released,
        Down ? 1.f : 0.f,false,FPlatformTime::Cycles64()));
#if WITH_EDITOR
    if (Editor.IsSet()) V->OnGameViewportInputKey()=Editor.GetValue();
#endif
    if (Jumping)
    {
        Result->SetBoolField(Down ? TEXT("jump_down") : TEXT("jump_up"),Down ? JumpReceived : JumpReleased);
        return;
    }
    Result->SetBoolField(Down ? TEXT("handled") : TEXT("up_handled"),Handled);
    Result->SetBoolField(Down ? TEXT("viewport_down") : TEXT("viewport_up"),Down ? Received : Released);
}

void FTraversal::Sample(const FObservation& E, const FString& Owner)
{
    if (!E.Detail || !Goal.IsValid()) return;
    const FString Who=E.Track==TEXT("anim") ? Owner : Field(E.Detail,TEXT("owner"));
    if (E.Track==TEXT("contacts") && Who!=Goal->GetName()) return;
    if (E.Track==TEXT("fx") && (Who!=Owner && Who!=Goal->GetName())) return;
    if (E.Source==TEXT("first_observed")) return;
    if (Evidence.Num()==8) { Overflow=true; return; }
    auto Row=MakeShared<FJsonObject>();
    Row->SetStringField(TEXT("event"),E.Kind.ToString());
    Row->SetNumberField(TEXT("seq"),E.Seq);
    Row->SetNumberField(TEXT("sim_s"),E.Sim);
    Row->SetStringField(TEXT("actor"),Who);
    Row->SetStringField(TEXT("object"),Field(E.Detail,TEXT("object")));
    if (E.Track==TEXT("anim")) Row->SetStringField(TEXT("sequences"),Field(E.Detail,TEXT("sequences")));
    if (E.Track==TEXT("fx")) Row->SetStringField(TEXT("system"),Field(E.Detail,TEXT("system")));
    Row->SetNumberField(TEXT("lifetime"),E.Detail->GetNumberField(TEXT("lifetime")));
    Evidence.Add(MakeShared<FJsonValueObject>(Row));
}

void FTraversal::Cost(double Start)
{
    const double Us=(FPlatformTime::Seconds()-Start)*1e6;
    CostUs+=Us;
    MaxUs=FMath::Max(MaxUs,Us);
    ++Samples;
}

void FTraversal::Finalize()
{
    if (!Mouse.IsNearlyZero()) Result->SetNumberField(TEXT("axis_events"),AxisEvents);
    if (Samples)
    {
        Result->SetNumberField(TEXT("step_mean_us"),FMath::RoundToDouble(CostUs*10/Samples)/10);
        Result->SetNumberField(TEXT("step_max_us"),FMath::RoundToDouble(MaxUs*10)/10);
    }
    if (LastDistance>=0) Result->SetNumberField(TEXT("distance_cm"),FMath::RoundToInt(LastDistance));
    if (LastAngle>=0) Result->SetNumberField(TEXT("error_deg"),FMath::RoundToDouble(LastAngle*100)/100);
    if (LastShift>=0) Result->SetNumberField(TEXT("shift_cm"),FMath::RoundToDouble(LastShift*100)/100);
    if (Evidence.Num()) Result->SetArrayField(TEXT("callbacks"),Evidence);
    if (Overflow) Result->SetBoolField(TEXT("callbacks_truncated"),true);
}

FString FTraversal::Step(ACharacter* Pawn, APlayerController* PC, UEnhancedPlayerInput* Input, int64 Tick)
{
    auto* A = Goal.Get();
    if ((A && A->IsActorBeingDestroyed()) || (!A && !Goal.IsExplicitlyNull())) return TEXT("lost_actor");
    if (AimMesh.IsStale() || (AimMesh.IsValid() && (AimMesh->GetOwner()!=A || !AimMesh->IsRegistered() ||
        !AimMesh->IsVisible() || AimMesh->bHiddenInGame || !A || A->IsHidden()))) return TEXT("lost_mesh");
    if (Phase==EPhase::Observe) return {};
    if ((A || Place) && (!Input || !Look.IsValid() || Move.IsStale() || Jump.IsStale() || Use.IsStale()))
        return TEXT("stale_action");
    auto Inject = [&](const auto& Asset, double X, double Y=0.)
    {
        if (OnInput) OnInput();
        Input->InjectInputForAction(Asset.Get(),FInputActionValue(Asset->ValueType,FVector(X,Y,0)));
    };
    auto* Movement = Pawn ? Pawn->GetCharacterMovement() : nullptr;
    const FVector Pos = Pawn ? Pawn->GetActorLocation() : FVector::ZeroVector;
    // Keys, the mouse and strokes run without a Character. Aiming and moving do not.
    if (Phase!=EPhase::Use && !Movement) return TEXT("target_changed");
    if (Phase==EPhase::Start)
    {
        Origin=Pos;
        if (A) Result->SetStringField(TEXT("actor"),A->GetName().Left(128));
        if (Use.IsValid()) Result->SetStringField(TEXT("use_action"),Use->GetName());
        Begin=Tick;
        Phase=(Jump.IsValid() || JumpButton.IsValid()) ? EPhase::Launch : EPhase::Track;
        if (Move.IsValid()) Result->SetNumberField(TEXT("move_start_cm"),FVector::Dist2D(Pos,Place ? *Place : A->GetActorLocation()));
    }
    if (Phase==EPhase::Launch || Phase==EPhase::Flight)
    {
        if (Phase==EPhase::Launch)
        {
            if (!Movement->IsMovingOnGround()) return TEXT("not_grounded");
            if (Tick-Begin>=4)
            {
                if (FVector::Dist2D(Origin,Pos)<.1) return TEXT("no_progress");
                StartZ=Pos.Z;
                LaunchTime=Pawn->GetWorld()->GetTimeSeconds();
                if (JumpButton.IsValid())
                {
                    if (PC->IsInputKeyDown(JumpButton)) return TEXT("key_busy");
                    Send(true,true);
                    if (!JumpReceived) return TEXT("viewport_missed");
                }
                else Inject(Jump,1);
                Result->SetNumberField(TEXT("jump_tick"),Tick);
                Result->SetNumberField(TEXT("jump_sim_s"),LaunchTime);
                Phase=EPhase::Flight;
            }
        }
        else
        {
            if (JumpHeld)
            {
                Send(false,true);
                if (!JumpReleased) return TEXT("release_unobserved");
            }
            if (!Air && Pawn->GetWorld()->GetTimeSeconds()-LaunchTime>.6) return TEXT("no_takeoff");
        }
        Inject(Move,0,1);
        return {};
    }
    if (Phase==EPhase::Track)
    {
        FVector Eye;
        FRotator View;
        PC->GetPlayerViewPoint(Eye,View);
        FVector Point;
        FBox Aimed(ForceInit);    // The box of the one instance that was asked for.
        if (Place) Point=*Place;
        else if (InstanceAt || Instance!=INDEX_NONE)
        {
            const auto* Instanced=Cast<UInstancedStaticMeshComponent>(AimMesh.Get());
            FTransform At;
            if (InstanceAt)
            {
                if (!Instanced) return TEXT("not_instanced");
                if (Instanced->GetInstanceCount()>100000) return TEXT("instance_limit");
                int32 Match=INDEX_NONE;
                for (int32 I=0; I<Instanced->GetInstanceCount(); ++I)
                {
                    if (!Instanced->GetInstanceTransform(I,At,true)) return TEXT("stale_instance");
                    const double Distance=FVector::Dist(At.GetLocation(),*InstanceAt);
                    if (Distance>50) continue;
                    if (Match!=INDEX_NONE) return TEXT("instance_ambiguous");
                    Match=I;
                    Result->SetNumberField(TEXT("instance_offset_cm"),Distance);
                }
                if (Match==INDEX_NONE) return TEXT("instance_not_there");
                Instance=Match;
            }
            if (!Instanced || !Instanced->GetStaticMesh() || !Instanced->GetInstanceTransform(Instance,At,true))
                return TEXT("stale_instance");
            Aimed=Instanced->GetStaticMesh()->GetBounds().GetBox().TransformBy(At);
            Point=Aimed.GetCenter();
        }
        else Point=AimMesh.IsValid() ? AimMesh->Bounds.Origin : A->GetActorLocation();
        Point+=FVector(0,0,Offset);
        double FillError=0;
        FVector2D FramingError=FVector2D::ZeroVector;
        const bool Occupied=Anchor==TEXT("occupied");
        if (Occupied)
        {
            auto* Mesh=AimMesh.Get();
            if (!Mesh) return TEXT("lost_mesh");
            if (!InteriorLocal)
            {
                const auto Choices=FLiveReads::Interior(Mesh,Eye,View);
                int Attempts=0;
                for (const FVector& Candidate:Choices)
                {
                    ++Attempts;
                    FHitResult Probe;
                    Pawn->GetWorld()->LineTraceSingleByChannel(Probe,Eye,Eye+(Candidate-Eye)*1.5,
                        ECC_Visibility,FCollisionQueryParams(NAME_None,false,Pawn));
                    if (Probe.bBlockingHit && Probe.GetComponent()==Mesh)
                    {
                        InteriorLocal=Mesh->GetComponentTransform().InverseTransformPosition(Candidate);
                        FSample::Vector(Result,TEXT("aim_point"),Candidate);
                        break;
                    }
                    Result->SetStringField(TEXT("visibility_hit"),GetNameSafe(Probe.GetActor())+TEXT(".")+GetNameSafe(Probe.GetComponent()));
                    Result->SetStringField(TEXT("visibility_reason"),WhyNot(A,Aimed,Probe,Eye,(Candidate-Eye).GetSafeNormal()));
                }
                Result->SetNumberField(TEXT("candidate_traces"),Attempts);
                if (!InteriorLocal)
                {
                    Result->SetBoolField(TEXT("visibility_target"),false);
                    return Attempts ? TEXT("visibility_miss") : TEXT("anchor_unavailable");
                }
                Result->RemoveField(TEXT("visibility_hit"));
                Result->RemoveField(TEXT("visibility_reason"));
            }
            Point=Mesh->GetComponentTransform().TransformPosition(InteriorLocal.GetValue());
        }
        if (Observer && (Fill>0 || (!Occupied && !Anchor.IsEmpty())))
        {
            auto Shape=Observer->Shape(Observer->Watch.Id,PC,false,false,{},Anchor,true);
            if (Fill>0)
            {
                double Actual=0;
                if (!Shape->TryGetNumberField(TEXT("fill"),Actual)) return TEXT("projection_unavailable");
                int32 W=0,H=0;
                PC->GetViewportSize(W,H);
                if (W<=0 || H<=0) return TEXT("projection_unavailable");
                const auto& Rect=Shape->GetArrayField(TEXT("screen_bounds"));
                const double Tall=Rect[3]->AsNumber()-Rect[1]->AsNumber();
                double Bottom=1.-Margin;
                if (AvoidPawn)
                {
                    FVector2D Top;
                    if (PC->ProjectWorldLocationToScreen(Pos+FVector(0,0,Pawn->GetSimpleCollisionHalfHeight()),Top,true))
                        Bottom=FMath::Clamp(Top.Y/H-.025,Margin+.1,1.-Margin);
                }
                const double Limit=FMath::Min(1.-2*Margin,(Bottom-Margin)*Actual/FMath::Max(.001,Tall));
                double GoalWidth=LookOnly ? Limit : FMath::Min(Fill,Limit);
                const double Y=FMath::Min(.5,(Bottom+Margin)*.5);
                for (const auto& Label:Labels)
                    if (FMath::Abs(Label.Y/H-Y)<Tall*.5+.04)
                        GoalWidth=FMath::Min(GoalWidth,2.*FMath::Abs(Label.X/W-.5)-.1);
                if (GoalWidth<.05) return TEXT("no_clear_frame");
                if (LookOnly && Actual>GoalWidth+.03) return TEXT("no_clear_frame");
                if (LookOnly) GoalWidth=Actual;
                Result->SetNumberField(TEXT("effective_fill"),GoalWidth);
                FillError=GoalWidth-Actual;
                FramingError=FVector2D((Shape->GetNumberField(TEXT("screen_x"))-.5)*80.,
                    (Y-Shape->GetNumberField(TEXT("screen_y")))*80.*H/W);
                Result->SetNumberField(TEXT("fill"),Actual);
                if (FVector::Dist2D(Origin,Pos)>1500) return TEXT("travel_limit");
            }
            if (!Occupied && !Anchor.IsEmpty())
            {
                const FValues* XYZ;
                if (!Shape->TryGetArrayField(TEXT("aim_point"),XYZ) || XYZ->Num()!=3) return TEXT("anchor_unavailable");
                Point=FVector((*XYZ)[0]->AsNumber(),(*XYZ)[1]->AsNumber(),(*XYZ)[2]->AsNumber());
            }
        }
        const double Distance=FVector::Dist2D(Pos,Point);
        const bool Near=Fill>0 ? LookOnly || FMath::Abs(FillError)<=.03 : Range==0 || Distance<=Range;
        if (Navigate && !Routed && !Near)
        {
            Routed=true;
            UWorld* World=Pawn->GetWorld();
            auto* Nav=FNavigationSystem::GetCurrent<UNavigationSystemV1>(World);
            if (!Nav || !Nav->GetDefaultNavDataInstance(FNavigationSystem::DontCreate))
                Result->SetStringField(TEXT("path"),TEXT("direct_no_navdata"));
            else
            {
                FNavLocation End;
                if (!Nav->ProjectPointToNavigation(Point,End,FVector(100,100,300))) return TEXT("off_navmesh");
                auto* Path=UNavigationSystemV1::FindPathToLocationSynchronously(World,Movement->GetActorFeetLocation(),End.Location,Pawn);
                if (!Path || !Path->IsValid() || Path->IsPartial()) return TEXT("no_complete_path");
                if (Path->PathPoints.Num()>64) return TEXT("path_limit");
                for (int I=1; I+1<Path->PathPoints.Num(); ++I) Waypoints.Add(Path->PathPoints[I]);
                Result->SetStringField(TEXT("path"),TEXT("navmesh"));
                Result->SetNumberField(TEXT("corners"),Waypoints.Num());
            }
        }
        while (Waypoint<Waypoints.Num() && FVector::Dist2D(Pos,Waypoints[Waypoint])<55)
        {
            ++Waypoint;
            Best=BIG_NUMBER;
        }
        const bool Corner=!Near && Waypoint<Waypoints.Num();
        const FVector Steer=Corner ? Waypoints[Waypoint]+FVector(0,0,Pos.Z-Waypoints[Waypoint].Z) : Point;
        const double Remaining=Corner ? FVector::Dist2D(Pos,Steer) : Distance;
        FRotator Desired=Restore.Get((Steer-Eye).Rotation());
        if (Fill>0) Desired=View+FRotator(FramingError.Y,FramingError.X,0);
        if (PitchDegrees.IsSet()) Desired.Pitch=PitchDegrees.GetValue();
        // A walk to a place turns only toward it: the floor at the walker's feet need not be in the view.
        const bool Walking=Place && Range>0;
        if (Walking && !PitchDegrees.IsSet()) Desired.Pitch=View.Pitch;
        const auto Error=(Desired-View).GetNormalized();
        const double Angle=FMath::RadiansToDegrees(FMath::Acos(View.Vector().Dot(
            Fill>0 || Restore.IsSet() || PitchDegrees.IsSet() || Walking ? Desired.Vector() : (Point-Eye).GetSafeNormal())));
        const double Now=Pawn->GetWorld()->GetTimeSeconds();
        const double Progress=Fill>0 ? 1000.*FMath::Abs(FillError) : Remaining;
        if (Progress<Best-2) { Best=Progress; ProgressAt=Now; }
        LastDistance=Distance;
        // Require actual camera rotation against the last correction. A moving
        // target or a camera clamped at its pitch limit alone is not divergence.
        const double PitchDelta=FRotator::NormalizeAxis(View.Pitch-LastPitch);
        const bool WrongWay=LastAngle>Tolerance && Near && Angle>LastAngle+.1 &&
            FMath::Abs(Error.Pitch)>FMath::Abs(LastPitchError)+.1 &&
            Error.Pitch*LastPitchError>0 && FMath::Abs(PitchDelta)>.1 && PitchDelta*LastPitchError<0;
        DivergingTicks=WrongWay ? DivergingTicks+1 : 0;
        LastPitch=View.Pitch;
        LastPitchError=Error.Pitch;
        LastAngle=Angle;
        if (DivergingTicks>=3)
        {
            Result->SetNumberField(TEXT("suggested_pitch_sign"),-PitchSign);
            return TEXT("aim_diverged");
        }
        if (!Near && Now-ProgressAt>2)
        {
            FHitResult Obstacle;
            Pawn->GetWorld()->LineTraceSingleByChannel(Obstacle,Pos,Point,ECC_Pawn,
                FCollisionQueryParams(NAME_None,false,Pawn));
            Result->SetStringField(TEXT("pawn_ray"),GetNameSafe(Obstacle.GetActor()));
            return TEXT("no_progress");
        }
        // A view that stops short of the target ends the aim: it never turned when the game does not read this look
        // action, and it turned and stopped at a pitch limit or when the game holds the camera. While walking,
        // no_progress covers it.
        const bool Moved=TurnedAt>=0 && !View.Equals(Turned,.05);
        HasTurned|=Moved;
        if (TurnedAt<0 || Moved || !Near || Angle<=Tolerance) { Turned=View; TurnedAt=Now; }
        else if (Now-TurnedAt>1) return HasTurned ? TEXT("view_stopped") : TEXT("look_ignored");
        if (Fill>0 && !Near && Angle<10)
        {
            if (!Movement->IsMovingOnGround()) return TEXT("not_grounded");
            Inject(Move,0,FMath::Clamp(FillError*3.,-.65,.65));
        }
        else if (!Fill && !Near && FMath::Abs(Error.Yaw)<75)
        {
            const auto Local=FRotator(0,View.Yaw,0).UnrotateVector((Steer-Pos).GetSafeNormal2D());
            double Speed=FMath::Clamp((Remaining-(Corner ? 0. : Range)+12)/120.,.18,1.);
            Inject(Move,Local.Y*Speed,Local.X*Speed);
        }
        if (Corner || Angle>Tolerance)
        {
            if (!Result->HasField(TEXT("steer_tick"))) Result->SetNumberField(TEXT("steer_tick"),Tick);
            Inject(Look,FMath::Clamp(Error.Yaw*.45,-5.,5.),PitchSign*FMath::Clamp(Error.Pitch*.45,-5.,5.));
        }
        if (!Near || Angle>Tolerance || ((Range>0 || Fill>0) && Pawn->GetVelocity().Size2D()>10))
        {
            Stable=0;
            return {};
        }
        if (++Stable<3) return {};
        if (Restore.IsSet())
        {
            Result->SetBoolField(TEXT("camera_restored"),true);
            Result->SetNumberField(TEXT("residual_error_deg"),Angle);
        }
        FHitResult Hit;
        const double Reach=FMath::Max(20000.,FVector::Dist(Eye,Point)*1.5);
        Pawn->GetWorld()->LineTraceSingleByChannel(Hit,Eye,Eye+View.Vector()*Reach,ECC_Visibility,
            FCollisionQueryParams(NAME_None,false,Pawn));
        const UPrimitiveComponent* Part=Hit.GetComponent();
        FString Under=GetNameSafe(Hit.GetActor());
        if ((AimMesh.IsValid() || Place) && Part) Under+=TEXT(".")+Part->GetName();
        if (Part && Part->IsA<UInstancedStaticMeshComponent>() && Hit.Item>=0)
            Under+=FString::Printf(TEXT("#%d"),Hit.Item);
        Result->SetStringField(TEXT("visibility_hit"),Under);
        if (Place)
        {
            // There is no target to compare with: say what is there, and how far it and the place are.
            if (Hit.bBlockingHit) Result->SetNumberField(TEXT("hit_cm"),FMath::RoundToInt(Hit.Distance));
            Result->SetNumberField(TEXT("point_cm"),FMath::RoundToInt(FVector::Dist(Eye,Point)));
            Result->SetNumberField(TEXT("aim_tick"),Tick);
            return TEXT("aimed");
        }
        // Another mesh of the target's own actor hides it as another actor would. A collision shape does not, because
        // nobody sees it.
        const auto* Seen=Cast<UMeshComponent>(Part);
        const bool OnTarget=Instance!=INDEX_NONE ? Part==AimMesh.Get() && Hit.Item==Instance : Hit.GetActor()==A &&
            (!AimMesh.IsValid() || Part==AimMesh.Get() ||
             (!RequireHit && (!Seen || !Seen->IsVisible() || Seen->bHiddenInGame)));
        Result->SetBoolField(TEXT("visibility_target"),OnTarget);
        if (Instance!=INDEX_NONE)
        {
            Result->SetNumberField(TEXT("instance"),Instance);
            if (Hit.bBlockingHit) Result->SetNumberField(TEXT("hit_cm"),FMath::RoundToInt(Hit.Distance));
        }
        if (!OnTarget) Result->SetStringField(TEXT("visibility_reason"),WhyNot(A,Aimed,Hit,Eye,View.Vector()));
        Result->SetNumberField(TEXT("aim_tick"),Tick);
        Result->SetNumberField(TEXT("travel_cm"),FMath::RoundToInt(FVector::Dist2D(Origin,Pos)));
        if (RequireHit && !OnTarget) return TEXT("visibility_miss");
        if (!Use.IsValid() && !Button.IsValid()) return TEXT("aimed");
        if (GuardAim && Field(Result,TEXT("visibility_reason"))==TEXT("in_way")) return TEXT("aim_blocked");
        Reference=A->GetActorLocation();
        if (Shift>0 && A->GetVelocity().Size()>1) return TEXT("target_moving");
        if (!Flag.IsEmpty())
        {
            bool Value=false;
            if (!InspectObject(A)->TryGetBoolField(Flag,Value)) return TEXT("unknown_flag");
            if (Value) return TEXT("already_true");
            Result->SetStringField(TEXT("false_before"),Flag);
        }
        Phase=EPhase::Use;
    }
    if (Phase==EPhase::Use)
    {
        for(auto& O:Overlays)
            if(O.Down && O.End==OverlayTick && !SendOverlay(O,false))return TEXT("release_unobserved");
        for(auto& O:Overlays)
        {
            if(O.Action.IsStale())return TEXT("stale_action");
            if(O.Action.IsValid())
            {
                if(!Input)return TEXT("stale_action");
                if(OverlayTick>=O.Start && OverlayTick<O.End) Inject(O.Action,O.Value.X,O.Value.Y);
            }
            else if(O.Start==OverlayTick)
            {
                if(PC->IsInputKeyDown(O.Key))return TEXT("key_busy");
                if(!SendOverlay(O,true))return TEXT("viewport_missed");
            }
        }
        ++OverlayTick;
        if(!Overlays.IsEmpty()) Result->SetNumberField(TEXT("overlays"),Overlays.Num());
        if (!Result->HasField(TEXT("press_tick")))
        {
            if (Button.IsValid() && PC->IsInputKeyDown(Button)) return TEXT("key_busy");
            Result->SetNumberField(TEXT("press_tick"),Tick);
            Result->SetNumberField(TEXT("press_sim_s"),PC->GetWorld()->GetTimeSeconds());
            if (Button.IsValid())
            {
                Send(true);
                if (!IsValid(PC) || !PC->GetWorld()) return TEXT("target_changed");
                if (!Received) return TEXT("viewport_missed");
            }
        }
        const double Elapsed=PC->GetWorld()->GetTimeSeconds()-Result->GetNumberField(TEXT("press_sim_s"));
        if (HoldSeconds>0 ? Elapsed<HoldSeconds || StrokePosition<Stroke.Num() : Hold-- > 0)
        {
            if (Stroke.Num() || !Mouse.IsNearlyZero())
            {
                auto* V=Route.Get();
                if (!V || !V->Viewport) return TEXT("no_viewport");
                if (Stroke.Num() && HoldSeconds>0)
                {
                    // Integrate fractional samples so time scaling preserves total drag distance.
                    const double End=FMath::Min(1.,(Elapsed+PC->GetWorld()->GetDeltaSeconds())/HoldSeconds)*Stroke.Num();
                    if (End<=StrokePosition) return {};
                    Mouse=FVector2D::ZeroVector;
                    while (StrokePosition<End)
                    {
                        const int32 Index=int32(StrokePosition);
                        const double Next=FMath::Min(End,double(Index+1));
                        Mouse+=Stroke[Index]*(Next-StrokePosition);
                        StrokePosition=Next;
                    }
                    if (FMath::Abs(Mouse.X)>200 || FMath::Abs(Mouse.Y)>200) return TEXT("invalid_mouse");
                    if (Mouse.IsNearlyZero()) return {};
                }
                else if (Stroke.Num()) Mouse=Stroke[Stroke.Num()-1-Hold];
                int32 Before=AxisEvents;
                for (int Axis=0; Axis<2; ++Axis)
                {
                    if (Mouse[Axis]==0) continue;
                    if (OnInput) OnInput();
                    V->InputAxis(FInputKeyEventArgs(V->Viewport,IPlatformInputDeviceMapper::Get().GetDefaultInputDevice(),
                        Axis ? EKeys::MouseY : EKeys::MouseX,float(Mouse[Axis]),PC->GetWorld()->GetDeltaSeconds(),
                        1,FPlatformTime::Cycles64()));
                }
                if (!Mouse.IsNearlyZero() && Before==AxisEvents) return TEXT("axis_missed");
            }
            if (Use.IsValid()) Inject(Use,1);
            return {};
        }
        if (Held) Send(false);
        for (auto& O:Overlays)
            if (O.Down && O.End==MAX_int32 && !SendOverlay(O,false)) return TEXT("release_unobserved");
        Result->SetNumberField(TEXT("release_tick"),Tick);
        if (Button.IsValid() && !Released) return TEXT("release_unobserved");
        Phase=EPhase::Observe;
        if (!Shift && Flag.IsEmpty()) return TEXT("delivered");
    }
    return {};
}

// Why the crosshair test found something else than the target: in_way, target_no_collision, hit_behind_target or
// nothing_hit. Only a hit nearer than the target is in the way.
FString FTraversal::WhyNot(AActor* A,FBox Box,const FHitResult& Hit,const FVector& Eye,const FVector& Dir) const
{
    UMeshComponent* Mesh=AimMesh.Get();
    if (!Box.IsValid) Box=Mesh ? Mesh->Bounds.GetBox() : A->GetComponentsBoundingBox(true);
    double Enter=0, Leave=BIG_NUMBER;    // Where the ray is inside the box, as distances from the eye.
    for (int K=0; K<3; ++K)
    {
        if (FMath::Abs(Dir[K])<1e-6) continue;
        double T0=(Box.Min[K]-Eye[K])/Dir[K], T1=(Box.Max[K]-Eye[K])/Dir[K];
        if (T0>T1) Swap(T0,T1);
        Enter=FMath::Max(Enter,T0);
        Leave=FMath::Min(Leave,T1);
    }
    if (Enter>Leave) Enter=Leave=FVector::DotProduct(Box.GetCenter()-Eye,Dir);
    if (Hit.bBlockingHit && Hit.Distance<Enter-1) return TEXT("in_way");
    const auto Stops=[this](UPrimitiveComponent* C)
    {
        if (!C->IsQueryCollisionEnabled() || C->GetCollisionResponseToChannel(ECC_Visibility)!=ECR_Block) return false;
        // An instanced mesh has one body for each instance, and none of its own.
        const int32 Index=C->IsA<UInstancedStaticMeshComponent>() ? FMath::Max(Instance,0) : INDEX_NONE;
        const FBodyInstance* Body=C->GetBodyInstance(NAME_None,false,Index);
        return Body && Body->IsValidBodyInstance() && Body->GetBodyBounds().IsValid;
    };
    bool Solid=Mesh && Stops(Mesh);
    if (!Mesh)
        for (UActorComponent* C:A->GetComponents())
            if (auto* P=Cast<UPrimitiveComponent>(C)) Solid|=Stops(P);
    if (!Solid) return TEXT("target_no_collision");
    if (!Hit.bBlockingHit) return TEXT("nothing_hit");
    return Hit.Distance>Leave+1 ? TEXT("hit_behind_target") : TEXT("in_way");
}

FString FTraversal::Observe(ACharacter* Pawn, int64 Tick)
{
    if (Phase==EPhase::Flight)
    {
        auto* M = Pawn ? Pawn->GetCharacterMovement() : nullptr;
        if (!M) return TEXT("target_changed");
        Rise=FMath::Max(Rise,Pawn->GetActorLocation().Z-StartZ);
        if (!Air && M->IsFalling() && Pawn->GetVelocity().Z>0)
        {
            Air=true;
            Result->SetNumberField(TEXT("air_tick"),Tick);
            Result->SetNumberField(TEXT("air_sim_s"),Pawn->GetWorld()->GetTimeSeconds());
        }
        if (Air && Rise>0 && M->IsMovingOnGround())
        {
            Result->SetNumberField(TEXT("land_tick"),Tick);
            Result->SetNumberField(TEXT("land_sim_s"),Pawn->GetWorld()->GetTimeSeconds());
            Result->SetStringField(TEXT("floor_component"),GetNameSafe(M->CurrentFloor.HitResult.GetComponent()));
            Result->SetNumberField(TEXT("rise_cm"),FMath::RoundToInt(Rise));
            Result->SetStringField(TEXT("floor"),GetNameSafe(M->CurrentFloor.HitResult.GetActor()));
            Phase=EPhase::Track;
        }
    }
    if ((Phase==EPhase::Use || Phase==EPhase::Observe) && Goal.IsValid())
    {
        const double Delta=FVector::Dist2D(Reference,Goal->GetActorLocation());
        if (Shift>0) LastShift=Delta;
        bool Changed=false;
        if (!Flag.IsEmpty() && !InspectObject(Goal.Get())->TryGetBoolField(Flag,Changed))
            return TEXT("unknown_flag");
        if ((Shift>0 && Delta>=Shift) || Changed)
        {
            Result->SetNumberField(TEXT("effect_tick"),Tick);
            Result->SetNumberField(TEXT("effect_sim_s"),Goal->GetWorld()->GetTimeSeconds());
            return TEXT("matched");
        }
    }
    return {};
}
}
