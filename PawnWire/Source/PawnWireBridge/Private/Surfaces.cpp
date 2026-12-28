// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "Misc/ScopeExit.h"
#include "WireContour.h"
#include "Traversal.h"
#include "LiveDelta.h"
#include "GameFramework/Character.h"
#include "Components/CapsuleComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/MeshComponent.h"
#include "Materials/MaterialInterface.h"
#include "Materials/Material.h"
#include "Engine/Level.h"
#include "Engine/StaticMesh.h"
#include "Components/DynamicMeshComponent.h"
#include "DynamicMesh/DynamicMesh3.h"
#include "StaticMeshResources.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SplineMeshComponent.h"

namespace PawnWire
{
// Keep source order (including ties between anchors). A section's indices are local
// to its vertex buffer. Only remapped indices may reach the contour raster.
struct FWireGeometry
{
    static constexpr int32 IndexLimit=8192*3;
    TArray<int32> Indices;
    const TCHAR* Failure=nullptr;

    bool Accept(int64 Count)
    {
        if (Failure) return false;
        if (Count%3) Failure=TEXT("malformed");
        else if (Count>IndexLimit-Indices.Num()) Failure=TEXT("budget");
        return !Failure;
    }

    void Index(uint32 Id,int64 Count,int64 Base)
    {
        if (Id>=Count) Failure=TEXT("malformed");
        else if (Base+Id>MAX_int32) Failure=TEXT("budget");
        else Indices.Add(int32(Base+Id));
    }

    // For an incomplete index stream use the visible vertex buffers as an estimate.
    // Never combine a valid prefix of triangles with the rest of the point cloud.
    void Collect(const FObject& Row,TArray<FVector>& Points,int32 Limit,TArray<int32>* Faces,
                 int64 Stored,TFunctionRef<FVector(int64)> Position)
    {
        Row->SetNumberField(TEXT("vertices"),Stored);
        int64 Count=Stored;
        TMap<int32,int32> Remap;
        if (!Failure)
        {
            for (int32 Id:Indices) Remap.Add(Id,0);
            Remap.KeySort([](int32 A,int32 B){return A<B;});
            Count=Remap.Num();
            Row->SetNumberField(TEXT("referenced_vertices"),Count);
            Row->SetNumberField(TEXT("triangles"),Indices.Num()/3);
        }
        const int64 Step=FMath::Max<int64>(1,(Count+Limit-1)/Limit);
        Row->SetNumberField(TEXT("stride"),Step);
        Row->SetStringField(TEXT("topology"),Failure ? Failure : !Count ? TEXT("empty") :
                            Step>1 ? TEXT("sampled") : TEXT("indexed"));
        if (Failure)
        {
            for (int64 I=0; I<Stored; I+=Step) Points.Add(Position(I));
            return;
        }
        int32 Next=0;
        for (auto& Pair:Remap)
        {
            Pair.Value=Next++;
            if (Pair.Value%Step==0) Points.Add(Position(Pair.Key));
        }
        if (Faces && Step==1)
            for (int32 Id:Indices) Faces->Add(Remap.FindChecked(Id));
    }
};

static void Geometry(UMeshComponent* Mesh, const FObject& Row, TArray<FVector>* Sample=nullptr,int32 SampleLimit=4096,TArray<int32>* Faces=nullptr)
{
    FWireGeometry Data;
    const FTransform Transform=Mesh->GetComponentTransform();
    if (auto* Dynamic=Cast<UDynamicMeshComponent>(Mesh); Sample && Dynamic && Dynamic->GetDynamicMesh())
    {
        Dynamic->ProcessMesh([&](const UE::Geometry::FDynamicMesh3& Source)
        {
            Row->SetStringField(TEXT("provider"),TEXT("dynamic"));
            if (Source.TriangleCount() && Source.MaxTriangleID()>8192) Data.Failure=TEXT("budget");
            else for (int32 Id:Source.TriangleIndicesItr())
            {
                const auto T=Source.GetTriangle(Id);
                for (int32 V:{T.A,T.B,T.C})
                {
                    if (!Source.IsVertex(V)) Data.Failure=TEXT("malformed");
                    else Data.Indices.Add(V);
                }
            }
            TArray<int32> Sparse;
            if (Data.Failure && !Source.IsCompactV())
            {
                if (Source.MaxVertexID()>65536) { Row->SetStringField(TEXT("topology"),Data.Failure); return; }
                for (int32 Id:Source.VertexIndicesItr()) Sparse.Add(Id);
            }
            Data.Collect(Row,*Sample,SampleLimit,Faces,Source.VertexCount(),[&](int64 Id)
            {
                return Transform.TransformPosition(Source.GetVertex(Sparse.IsEmpty() ? int32(Id) : Sparse[int32(Id)]));
            });
        });
        return;
    }
    // Resident CPU data only. Never force a streaming load or GPU readback.
    if (auto* Static=Cast<UStaticMeshComponent>(Mesh); Sample && Static)
    {
        UStaticMesh* Asset=Static->GetStaticMesh();
        if (!Asset || Asset->IsCompiling()) return;
        auto* Render=Asset->GetRenderData();
        if (!Render || !Render->LODResources.Num()) return;
        const auto& LOD=Render->LODResources.Last();
        const auto& Buffer=LOD.VertexBuffers.PositionVertexBuffer;
        auto* Spline=Cast<USplineMeshComponent>(Static);
        auto* Instances=Cast<UInstancedStaticMeshComponent>(Static);
        const int32 Copies=Instances ? Instances->GetInstanceCount() : 1;
        const int64 N=Buffer.GetNumVertices();
        if (!N || !Buffer.GetAllowCPUAccess() || !Buffer.GetVertexData()) return;
        const auto& Index=LOD.IndexBuffer;
        if (!Copies || LOD.Sections.IsEmpty()) Data.Indices.Reset();
        else if (LOD.Sections.Num()>256 || Copies>8192) Data.Failure=TEXT("budget");
        else if (!Index.GetAllowCPUAccess() || !Index.GetIndexDataSize()) Data.Failure=TEXT("unavailable");
        else
        {
            const auto View=Index.GetArrayView();
            for (const auto& Section:LOD.Sections)
            {
                const int64 End=int64(Section.FirstIndex)+3LL*Section.NumTriangles;
                if (End>View.Num()) { Data.Failure=TEXT("malformed"); break; }
                if (!Data.Accept((End-Section.FirstIndex)*Copies)) break;
                for (int32 I=0; I<Copies; ++I)
                    for (int64 K=Section.FirstIndex; K<End; ++K) Data.Index(View[int32(K)],N,I*N);
            }
        }
        FTransform At=Transform;
        int32 Last=-1;
        bool Missing=false;
        Data.Collect(Row,*Sample,SampleLimit,Faces,Copies*N,[&](int64 I)
        {
            const int32 Instance=int32(I/N);
            if (Instances && Instance!=Last && !Instances->GetInstanceTransform(Instance,At,true)) Missing=true;
            Last=Instance;
            FVector Local(Buffer.VertexPosition(uint32(I%N)));
            if (Spline)
            {
                const int32 Axis=int32(Spline->GetForwardAxis());
                const auto Slice=Spline->CalcSliceTransform(float(Local[Axis]));
                Local[Axis]=0;
                Local=Slice.TransformPosition(Local);
            }
            return At.TransformPosition(Local);
        });
        if (Missing)
        {
            Sample->Reset();
            if (Faces) Faces->Reset();
            Row->SetStringField(TEXT("topology"),TEXT("unavailable"));
            return;
        }
        Row->SetStringField(TEXT("provider"),Instances ? TEXT("instances") : Spline ? TEXT("spline") : TEXT("static"));
        Row->SetNumberField(TEXT("lod"),Render->LODResources.Num()-1);
        return;
    }
    // Read only the stock procedural layout. No optional plugin link.
    if (Mesh->GetClass()->GetName()!=TEXT("ProceduralMeshComponent")) return;
    auto* Sections=FindFProperty<FArrayProperty>(Mesh->GetClass(),TEXT("ProcMeshSections"));
    auto* Section=Sections ? CastField<FStructProperty>(Sections->Inner) : nullptr;
    auto* Vertices=Section ? FindFProperty<FArrayProperty>(Section->Struct,TEXT("ProcVertexBuffer")) : nullptr;
    auto* Vertex=Vertices ? CastField<FStructProperty>(Vertices->Inner) : nullptr;
    auto* Point=Vertex ? FindFProperty<FStructProperty>(Vertex->Struct,TEXT("Position")) : nullptr;
    if (!Point || Point->Struct!=TBaseStructure<FVector>::Get()) return;
    auto* Visible=FindFProperty<FBoolProperty>(Section->Struct,TEXT("bSectionVisible"));
    auto* Indices=FindFProperty<FArrayProperty>(Section->Struct,TEXT("ProcIndexBuffer"));
    if (!Visible || !Indices || !CastField<FUInt32Property>(Indices->Inner)) Data.Failure=TEXT("unavailable");
    FScriptArrayHelper Parts(Sections,Sections->ContainerPtrToValuePtr<void>(Mesh));
    if (Parts.Num()>64) { Row->SetBoolField(TEXT("section_limit"),true); Row->SetStringField(TEXT("topology"),TEXT("budget")); return; }
    Row->SetStringField(TEXT("provider"),TEXT("procedural"));
    int64 Count=0;
    TArray<FScriptArrayHelper> Buffers;
    for (int I=0; I<Parts.Num(); ++I)
    {
        auto* Part=Parts.GetRawPtr(I);
        if (Visible && !Visible->GetPropertyValue_InContainer(Part)) continue;
        auto& Buffer=Buffers.Emplace_GetRef(Vertices,Vertices->ContainerPtrToValuePtr<void>(Part));
        if (!Data.Failure)
        {
            FScriptArrayHelper Tri(Indices,Indices->ContainerPtrToValuePtr<void>(Part));
            if (Data.Accept(Tri.Num()))
                for (int J=0; J<Tri.Num(); ++J)
                    Data.Index(*reinterpret_cast<const uint32*>(Tri.GetRawPtr(J)),Buffer.Num(),Count);
        }
        Count+=Buffer.Num();
    }
    TArray<FVector> Detail;
    int PartIndex=0;
    int64 Base=0;
    Data.Collect(Row,Sample ? *Sample : Detail,Sample ? SampleLimit : 600,Faces,Count,[&](int64 Id)
    {
        while (Id-Base>=Buffers[PartIndex].Num()) Base+=Buffers[PartIndex++].Num();
        auto* V=Buffers[PartIndex].GetRawPtr(int32(Id-Base));
        return Transform.TransformPosition(*Point->ContainerPtrToValuePtr<FVector>(V));
    });
    if (!Sample)
    {
        FValues XYZ;
        for (const auto& P:Detail)
            for (int Axis=0; Axis<3; ++Axis)
                XYZ.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble((P-Mesh->Bounds.Origin)[Axis]*10)/10));
        Row->SetArrayField(TEXT("relative_xyz_cm"),XYZ);
    }
}

TOptional<uint32> FLiveReads::GeometrySignature(UMeshComponent* Mesh,int32 Limit)
{
    TArray<FVector> Points;
    auto Info=MakeShared<FJsonObject>();
    TArray<int32> Faces;
    Geometry(Mesh,Info,&Points,Limit,&Faces);
    if (!Info->HasField(TEXT("vertices"))) return {};
    uint32 Hash=HashCombineFast(GetTypeHash(Field(Info,TEXT("topology"))),GetTypeHash(Points.Num()));
    for (int32 Id:Faces) Hash=HashCombineFast(Hash,GetTypeHash(Id));
    for (const auto& P:Points)
    {
        const FVector Local=Mesh->GetComponentTransform().InverseTransformPosition(P);
        Hash=HashCombineFast(Hash,GetTypeHash(FIntVector(FMath::RoundToInt(Local.X*10),
            FMath::RoundToInt(Local.Y*10),FMath::RoundToInt(Local.Z*10))));
    }
    return Hash;
}

FObject FLiveReads::Surfaces(const FObject& Q,ACharacter* Pawn,APlayerController* PC)
{
    FString Filter=Field(Q,TEXT("filter")), Id=Field(Q,TEXT("mesh"));
    if (Filter.Len()>128 || Id.Len()>64) return Status(TEXT("invalid_filter"));
    if (Field(Q,TEXT("query"))==TEXT("track") && (Q->HasField(TEXT("find")) || Id.StartsWith(TEXT("f"))))
    {
        if (!Filter.IsEmpty()) return Status(TEXT("invalid_selector"));
        UMeshComponent* M=nullptr;
        auto Selected=SelectMesh(Q,PC,M);
        if (!M) return Selected;
        Watch={M,M->GetOwner(),LiveId(TEXT("w")),{},M->Bounds.Origin,2.*M->Bounds.BoxExtent};
        auto R=Shape(Watch.Id,PC);
        R->SetObjectField(TEXT("selected"),Selected);
        return R;
    }
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    auto R=Status(TEXT("ok"));
    FSample::Vector(R,TEXT("eye"),Eye);
    FSample::Vector(R,TEXT("look"),View.Vector());
    FSample::Vector(R,TEXT("pos"),Pawn->GetActorLocation());
    struct FItem { UMeshComponent* Component; FString Mat; double Dist; };
    TArray<FItem> Found;
    int Budget=16384;
    for (auto* Level: Pawn->GetWorld()->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A: Level->Actors)
        {
            if (--Budget<0) break;
            if (!IsValid(A) || A->IsHidden()) continue;
            for (auto* C: A->GetComponents())
            {
                if (--Budget<0) break;
                auto* M=Cast<UMeshComponent>(C);
                if (!IsValid(M) || !M->IsRegistered() || !M->IsVisible() || M->bHiddenInGame || M->Bounds.SphereRadius<=0) continue;
                if (!Id.IsEmpty() && Id!=FString::Printf(TEXT("m%08x"),GetTypeHash(FWeakObjectPtr(M)))) continue;
                double D=M->Bounds.GetBox().ComputeSquaredDistanceToPoint(Pawn->GetActorLocation());
                if (D>FMath::Square(15000.)) continue;
                FString Mat;
                for (int I=0; I<FMath::Min(4,M->GetNumMaterials()); ++I)
                    if (auto* Material=M->GetMaterial(I)) Mat+=GetNameSafe(Material->GetMaterial())+TEXT(" ");
                if (!Filter.IsEmpty() && !Mat.Contains(Filter) && !M->GetName().Contains(Filter) &&
                    !M->GetClass()->GetName().Contains(Filter)) continue;
                int J=0;
                while (J<Found.Num() && Found[J].Dist<=D) ++J;
                if (J<=32) Found.Insert(FItem{M,Mat.Left(128),D},J);
                if (Found.Num()>33) Found.Pop();
            }
        }
        if (Budget<0) break;
    }
    if (Field(Q,TEXT("query"))==TEXT("track"))
    {
        if (Budget<0) return Status(TEXT("incomplete_search"));
        if (Id.IsEmpty() && Filter.IsEmpty()) return Status(TEXT("selector_required"));
        if (Found.Num()!=1) return Status(Found.IsEmpty() ? TEXT("mesh_unavailable") : TEXT("ambiguous_mesh"));
        auto* M=Found[0].Component;
        Watch={M,M->GetOwner(),LiveId(TEXT("w")),{},M->Bounds.Origin,2.*M->Bounds.BoxExtent};
        return Shape(Watch.Id,PC);
    }
    if (!Id.IsEmpty() && Found.Num()!=1) return Status(TEXT("mesh_unavailable"));
    FValues Rows;
    for (const auto& Item: Found)
    {
        if (Rows.Num()>=32) break;
        auto* M=Item.Component;
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("mesh"),FString::Printf(TEXT("m%08x"),GetTypeHash(FWeakObjectPtr(M))));
        Row->SetStringField(TEXT("name"),M->GetName().Left(96));
        Row->SetStringField(TEXT("material"),Item.Mat.TrimEnd());
        FSample::Vector(Row,TEXT("center"),M->Bounds.Origin);
        FSample::Vector(Row,TEXT("extent"),M->Bounds.BoxExtent);
        if (!Id.IsEmpty()) Geometry(M,Row);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetBoolField(TEXT("truncated"),Budget<0 || Found.Num()>32);
    R->SetArrayField(TEXT("meshes"),Rows);
    return R;
}

void FLiveReads::FMeshWatch::Update()
{
    if (Id.IsEmpty() || !Lost.IsEmpty()) return;
    auto* M=Mesh.Get();
    auto* A=Owner.Get();
    if (!M || !A || A->IsActorBeingDestroyed() || A!=M->GetOwner() || !M->IsRegistered())
        Lost=TEXT("mesh_gone");
    else if (!M->IsVisible() || M->bHiddenInGame || A->IsHidden() || M->Bounds.SphereRadius<=0)
        Lost=TEXT("mesh_hidden");
}

static void MeasureEnvelope(const TArray<FVector>& Points,const FBox2D& Box,const FObject& R,bool Silhouette,bool Fine=false,TOptional<bool> Axis={});

// Project onto the camera plane at the mesh's central depth. A sampled
// envelope can have gaps, especially for disconnected or sparse meshes.
FObject FLiveReads::WatchHandle(const FString& Handle,APlayerController* PC)
{
    auto Selector=MakeShared<FJsonObject>();
    Selector->SetStringField(TEXT("mesh"),Handle);
    UMeshComponent* Mesh=nullptr;
    auto Selected=SelectMesh(Selector,PC,Mesh);
    if (!Mesh) return Selected;
    // A watch that already follows this mesh keeps its axes, so that two shapes of it compare.
    if (Watch.Id.IsEmpty() || !Watch.Lost.IsEmpty() || Watch.Mesh.Get()!=Mesh)
        Watch={Mesh,Mesh->GetOwner(),LiveId(TEXT("w")),{},Mesh->Bounds.Origin,2.*Mesh->Bounds.BoxExtent};
    return {};
}

FObject FLiveReads::Form(UMeshComponent* Mesh,APlayerController* PC,const FVector* Start,const FVector& End)
{
    const auto Saved=Watch;
    FForm Before;
    // An earlier measurement counts as before only when the mesh still had that size when the plan began.
    if (const auto* Prior=Forms.Find(Mesh); Prior && Start && Prior->Local.Equals(*Start,2)) Before=*Prior;
    Watch={Mesh,Mesh->GetOwner(),LiveId(TEXT("w")),{},Mesh->Bounds.Origin,2.*Mesh->Bounds.BoxExtent};
    Watch.Reference=Before.Reference;
    Watch.Relative=Before.Relative;
    Watch.Vertical=Before.Vertical;
    const auto Measured=Shape(Watch.Id,PC);
    Watch=Saved;
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("handle"),RememberMesh(Mesh));
    R->SetStringField(TEXT("name"),Mesh->GetName().Left(64));
    FSample::Vector(R,TEXT("size_cm"),2.*End);
    if (Start) FSample::Vector(R,TEXT("size_before_cm"),2.*(*Start));
    // size_cm stays the engine's scaled local bounds, even when no faces survive.
    for (const TCHAR* Key:{TEXT("topology"),TEXT("contour_quality"),TEXT("measured_size_cm"),TEXT("estimate")})
    {
        if (Measured->HasField(Key)) R->SetField(Key,Measured->TryGetField(Key));
        if (Before.Values && Before.Values->HasField(Key))
            R->SetField(FString(Key)+TEXT("_before"),Before.Values->TryGetField(Key));
    }
    for (const TCHAR* Key:{TEXT("width"),TEXT("height"),TEXT("bow"),TEXT("concavity"),TEXT("symmetry"),TEXT("holes")})
    {
        double Now=0, Then=0;
        if (Measured->TryGetNumberField(Key,Now)) R->SetNumberField(Key,Now);
        if (Before.Values && Before.Values->TryGetNumberField(Key,Then))
            R->SetNumberField(FString(Key)+TEXT("_before"),Then);
    }
    return R;
}

FString FLiveReads::SightView(APlayerController* PC,AActor* Target,UMeshComponent* Mesh,const TOptional<FVector>& Point,int32 Instance) const
{
    if (!PC || (!Point && !Mesh && !Target)) return {};
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    FBox Box(ForceInit);
    if (Point) Box=FBox(*Point-FVector(5),*Point+FVector(5));
    else if (auto* Instanced=Cast<UInstancedStaticMeshComponent>(Mesh); Instanced && Instance>=0)
    {
        FTransform At;
        if (Instanced->GetStaticMesh() && Instanced->GetInstanceTransform(Instance,At,true))
            Box=Instanced->GetStaticMesh()->GetBoundingBox().TransformBy(At);
    }
    else if (Mesh) Box=Mesh->Bounds.GetBox();
    else Box=Target->GetComponentsBoundingBox(false);
    if (!Box.IsValid) return {};
    if (Mesh && (!Mesh->IsVisible() || Mesh->bHiddenInGame)) return TEXT("target_hidden");

    const FRotationMatrix Axes(View);
    const FVector Right=Axes.GetUnitAxis(EAxis::Y), Up=Axes.GetUnitAxis(EAxis::Z), Center=Box.GetCenter(), Half=Box.GetExtent();
    const auto Along=[&](const FVector& A){return FMath::Abs(A.X)*Half.X+FMath::Abs(A.Y)*Half.Y+FMath::Abs(A.Z)*Half.Z;};
    // The middle and four points toward the sides. A place has no size, so its points stand a hand around it, not under.
    TArray<FVector> Points={Center};
    const double Wide=Point ? 20. : .6*Along(Right), Tall=Point ? 20. : .6*Along(Up);
    Points.Add(Center+Right*Wide);
    Points.Add(Center-Right*Wide);
    Points.Add(Center+Up*Tall);
    if (!Point) Points.Add(Center-Up*Tall);

    int32 W=0,H=0;
    PC->GetViewportSize(W,H);
    if (W<=0 || H<=0) return {};
    const auto Inside=[&](const FVector& P)
    {
        FVector2D At;
        return PC->ProjectWorldLocationToScreen(P,At,true) && At.X>=0 && At.Y>=0 && At.X<=W && At.Y<=H;
    };
    int32 Out=0;
    TArray<FVector> Edges={Center};
    if (!Point)
        for (int I=0; I<8; ++I)
            Edges.Add(Center+.85*FVector((I&1)?Half.X:-Half.X,(I&2)?Half.Y:-Half.Y,(I&4)?Half.Z:-Half.Z));
    for (const auto& P:Edges) if (!Inside(P)) ++Out;
    if (Out==Edges.Num()) return TEXT("off_screen");

    UWorld* World=PC->GetWorld();
    APawn* Pawn=PC->GetPawn();
    const auto* Character=Cast<ACharacter>(Pawn);
    // The player's own character lets the aim trace through, but a picture shows it.
    const bool Hides=Character && Character!=Target && Character->GetCapsuleComponent() && Character->GetMesh() &&
        Character->GetMesh()->IsVisible() && !Character->GetMesh()->bOwnerNoSee && !Character->IsHidden();
    int32 Blocked=0;
    FString Blocker;
    for (const auto& P:Points)
    {
        FString By;
        if (Hides)
        {
            const auto* Capsule=Character->GetCapsuleComponent();
            const double Radius=Capsule->GetScaledCapsuleRadius();
            const FVector Axis(0,0,FMath::Max(0.,Capsule->GetScaledCapsuleHalfHeight()-Radius));
            const FVector Middle=Capsule->GetComponentLocation();
            FVector OnSight,OnBody;
            FMath::SegmentDistToSegmentSafe(Eye,P,Middle-Axis,Middle+Axis,OnSight,OnBody);
            const bool Within=FMath::PointDistToSegment(Eye,Middle-Axis,Middle+Axis)<=Radius;
            if (!Within && FVector::Dist(OnSight,OnBody)<Radius && FVector::Dist(OnSight,P)>5) By=Character->GetName();
        }
        const auto Onto=[&](const FHitResult& Hit)
        {
            return (Target && Hit.GetActor()==Target) || (Mesh && Hit.GetComponent()==Mesh) ||
                Box.ExpandBy(Point ? 12. : 3.).IsInside(Hit.ImpactPoint);
        };
        if (By.IsEmpty())
        {
            FHitResult Hit;
            const FCollisionQueryParams Params(NAME_None,true,Pawn);
            if (World->LineTraceSingleByChannel(Hit,Eye,P,ECC_Visibility,Params) && !Onto(Hit))
                By=GetNameSafe(Hit.GetActor());
            else if (World->LineTraceSingleByObjectType(Hit,Eye,P,FCollisionObjectQueryParams(ECC_Pawn),Params) && !Onto(Hit))
                By=GetNameSafe(Hit.GetActor());
        }
        if (!By.IsEmpty()) { ++Blocked; Blocker=By; }
    }
    if (Blocked)
        return TEXT("blocked_by=")+Blocker.Left(64)+(Blocked<Points.Num() ?
            FString::Printf(TEXT("(%d_of_%d_points)"),Blocked,Points.Num()) : FString());
    if (Out) return TEXT("cut_off");

    // Geometry that no trace hits, such as leaves without collision, can still hide the target. Look for any on the way.
    int32 Budget=32768;
    for (auto* Level:World->GetLevels())
    {
        if (!Level || !Level->bIsVisible) continue;
        for (AActor* A:Level->Actors)
        {
            if (--Budget<0) return TEXT("unverified(too_many_actors)");
            if (!IsValid(A) || A==Pawn || A==Target || A->IsHidden()) continue;
            for (auto* Component:A->GetComponents())
            {
                auto* Part=Cast<UMeshComponent>(Component);
                if (!Part || Part==Mesh || !Part->IsRegistered() || !Part->IsVisible() || Part->bHiddenInGame) continue;
                if (Part->IsQueryCollisionEnabled() && Part->GetCollisionResponseToChannel(ECC_Visibility)==ECR_Block) continue;
                const auto Crosses=[&](const FBox& Bounds)
                {
                    // A box around the camera or the target is a sky, a fog or a volume, which the ray does not cross into.
                    return Bounds.IsValid && !Bounds.IsInside(Eye) && !Bounds.IsInside(Center) &&
                        FMath::LineBoxIntersection(Bounds,Eye,Center,Center-Eye);
                };
                bool Across=false;
                if (auto* Many=Cast<UInstancedStaticMeshComponent>(Part))
                {
                    if (!Many->GetStaticMesh() || !FMath::LineBoxIntersection(Many->Bounds.GetBox(),Eye,Center,Center-Eye)) continue;
                    const auto Near=Many->GetInstancesOverlappingSphere((Eye+Center)*.5,FVector::Dist(Eye,Center)*.5,true);
                    if (Near.Num()>2048) Across=true;
                    else for (const int32 Index:Near)
                    {
                        FTransform At;
                        if (Many->GetInstanceTransform(Index,At,true) &&
                            Crosses(Many->GetStaticMesh()->GetBoundingBox().TransformBy(At))) { Across=true; break; }
                    }
                }
                else Across=Crosses(Part->Bounds.GetBox());
                if (Across) return TEXT("unverified_behind=")+A->GetName().Left(64)+TEXT(".")+Part->GetName().Left(64);
            }
        }
    }
    return TEXT("in_view");
}

// Perspective projection from this eye only. Never change the measurement reference.
// Store inverse depth so a pixel center maps back to the nearest triangle on its ray.
TArray<FVector> FLiveReads::Interior(UMeshComponent* Mesh,const FVector& Eye,const FRotator& View)
{
    TArray<FVector> Points;
    TArray<int32> Faces;
    auto Info=MakeShared<FJsonObject>();
    Geometry(Mesh,Info,&Points,4096,&Faces);
    if (Field(Info,TEXT("topology"))!=TEXT("indexed") || Points.IsEmpty()) return {};
    TArray<FVector2D> UV;
    FBox2D Box(ForceInit);
    for (auto& P:Points)
    {
        P=View.UnrotateVector(P-Eye);
        if (P.ContainsNaN() || P.X<=1.) return {};
        P.X=1./P.X;
        UV.Emplace(P.Y*P.X,P.Z*P.X);
        Box+=UV.Last();
    }
    constexpr int N=WireGrid;
    if (Box.GetSize().GetMax()<1.e-8) return {};
    const double Scale=(N-4)/Box.GetSize().GetMax();
    for (auto& V:UV) V=(V-Box.Min)*Scale+FVector2D(2,2);
    TArray<double> Depth;
    Depth.SetNumZeroed(N*N);
    if (!RasterWire(UV,Faces,[&](int Cell,int I,double A,double B)
    {
        const double D=A*Points[Faces[I]].X+B*Points[Faces[I+1]].X+(1-A-B)*Points[Faces[I+2]].X;
        Depth[Cell]=FMath::Max(Depth[Cell],D);
    })) return {};

    // Two passes give the distance to empty space in grid steps. Prefer deep
    // interiors near center, then spread the other attempts across the surface.
    TArray<int32> Margin;
    Margin.SetNumZeroed(N*N);
    for (int I=N; I<N*N-N; ++I)
        if (Depth[I]>0) Margin[I]=1+FMath::Min(Margin[I-1],Margin[I-N]);
    for (int I=N*N-N-1; I>=N; --I)
        Margin[I]=FMath::Min(Margin[I],1+FMath::Min(Margin[I+1],Margin[I+N]));
    const FVector2D Center=Box.GetSize()*(Scale*.5)+FVector2D(2,2);
    auto Pixel=[](int I){ return FVector2D(I%WireGrid+.5,I/WireGrid+.5); };
    TArray<FVector> Choices;
    for (int Attempt=0; Attempt<8; ++Attempt)
    {
        int Best=INDEX_NONE;
        double Score=-1.;
        for (int I=0; I<N*N; ++I)
        {
            if (Margin[I]<2) continue;
            const double Value=Margin[I]-FVector2D::DistSquared(Pixel(I),Center)/(N*N);
            if (Value>Score) { Best=I; Score=Value; }
        }
        if (Best==INDEX_NONE) break;
        const FVector2D Ray=Box.Min+(Pixel(Best)-FVector2D(2,2))/Scale;
        Choices.Add(Eye+View.RotateVector(FVector(1,Ray.X,Ray.Y)/Depth[Best]));
        for (int I=0; I<N*N; ++I)
            if (FVector2D::DistSquared(Pixel(I),Pixel(Best))<16*16) Margin[I]=0;
    }
    return Choices;
}

FObject FLiveReads::Shape(const FString& Id,APlayerController* PC,bool Silhouette,bool Fine,const FString& Reset,const FString& Anchor,bool AimOnly)
{
    if (Id.IsEmpty() || Id!=Watch.Id) return Status(TEXT("stale_watch"));
    Watch.Update();
    if (!Watch.Lost.IsEmpty()) return Status(Watch.Lost);
    auto* M=Watch.Mesh.Get();
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("watch"),Id);
    R->SetStringField(TEXT("name"),M->GetName().Left(96));
    FVector Eye;
    FRotator View;
    PC->GetPlayerViewPoint(Eye,View);
    const FVector Center=M->Bounds.Origin;
    const FVector Local=View.UnrotateVector(Center-Eye);
    const auto Error=Local.Rotation();
    const auto Round=[](double X){return FMath::RoundToDouble(X*100.)/100.;};
    R->SetNumberField(TEXT("yaw"),Round(Error.Yaw));
    R->SetNumberField(TEXT("pitch"),Round(Error.Pitch));
    R->SetNumberField(TEXT("distance"),Round(Local.Size()));
    R->SetNumberField(TEXT("shift"),Round((Center-Watch.InitialCenter).Size()));
    const FVector Size=2.*M->Bounds.BoxExtent;
    FSample::Vector(R,TEXT("size_cm"),Size);
    FSample::Vector(R,TEXT("delta_cm"),Size-Watch.InitialSize);
    FSample::Vector(R,TEXT("center"),Center);
    TArray<FVector> Points;
    TArray<int32> Faces;
    Geometry(M,R,&Points,4096,AimOnly ? nullptr : &Faces);
    if (!R->HasField(TEXT("topology"))) R->SetStringField(TEXT("topology"),TEXT("unavailable"));
    const FString Topology=Field(R,TEXT("topology"));
    const bool Indexed=Topology==TEXT("indexed");
    R->SetBoolField(TEXT("envelope_available"),false);
    if (!AimOnly) Forms.Remove(M);
    if (Topology==TEXT("empty"))
    {
        if (WorldSamples) WorldSamples->Reset();
        R->SetStringField(TEXT("basis"),TEXT("empty"));
        R->SetStringField(TEXT("contour_quality"),TEXT("empty"));
        R->SetNumberField(TEXT("samples"),0);
        R->SetBoolField(TEXT("in_frame"),false);
        return R;
    }
    const bool Bounds=Points.IsEmpty();
    if (Bounds)
    {
        const auto E=M->Bounds.BoxExtent;
        for (int I=0; I<8; ++I)
            Points.Add(Center+FVector((I&1)?E.X:-E.X,(I&2)?E.Y:-E.Y,(I&4)?E.Z:-E.Z));
    }
    if (WorldSamples) *WorldSamples=Points;
    if (!R->HasField(TEXT("provider"))) R->SetStringField(TEXT("provider"),Bounds ? TEXT("bounds") : TEXT("procedural"));
    R->SetNumberField(TEXT("samples"),Bounds ? 0 : Points.Num());
    R->SetStringField(TEXT("basis"),Bounds ? TEXT("bounds") : TEXT("vertices"));
    R->SetStringField(TEXT("contour_quality"),Indexed ? TEXT("unavailable") :
        Bounds ? TEXT("bounds_estimate") : Topology==TEXT("sampled") ? TEXT("sampled_estimate") :
        TEXT("vertex_estimate_includes_unreferenced"));
    // Numeric checks read the top level. Estimates cannot satisfy such checks.
    auto Metrics=Indexed ? R : MakeShared<FJsonObject>();
    if (!Indexed) R->SetObjectField(TEXT("estimate"),Metrics);
    const double BeginProjection=ProjectionMs ? FPlatformTime::Seconds() : 0;
    ON_SCOPE_EXIT { if (ProjectionMs) *ProjectionMs+=(FPlatformTime::Seconds()-BeginProjection)*1000; };
    // Orthographic coordinates in a stable frame. Live aim always uses world vertices.
    const FQuat Rotation=M->GetComponentQuat();
    if (!Reset.IsEmpty() && Reset!=TEXT("reset") && Reset!=TEXT("object")) return Status(TEXT("invalid_reference"));
    if (!Watch.Reference.IsSet() || !Reset.IsEmpty())
    {
        Watch.Vertical.Reset();
        Watch.Relative=Reset==TEXT("object") && !Bounds;
        Watch.Reference=View.Quaternion().Inverse()*(Watch.Relative ? Rotation : FQuat::Identity);
    }
    const FQuat Basis=Watch.Reference.GetValue()*(Watch.Relative ? Rotation.Inverse() : FQuat::Identity);
    R->SetStringField(TEXT("reference"),Watch.Relative ? TEXT("object") : TEXT("fixed"));
    TArray<FVector> Projected;
    FBox2D Ref(ForceInit);
    for (const auto& World:Points)
    {
        const auto P=Basis.RotateVector(World-Center);
        Projected.Add(P);
        Ref+=FVector2D(P.Y,P.Z);
    }
    Metrics->SetNumberField(TEXT("width"),Round(Ref.GetSize().X));
    Metrics->SetNumberField(TEXT("height"),Round(Ref.GetSize().Y));
    if (Ref.GetSize().GetMin()>.01)
        Metrics->SetNumberField(TEXT("aspect"),Ref.GetSize().GetMax()/Ref.GetSize().GetMin());
    if (!Bounds && !AimOnly)
    {
        FBox Measured(ForceInit);
        for (const auto& World:Points) Measured+=Rotation.UnrotateVector(World-Center);
        FSample::Vector(Metrics,TEXT("measured_size_cm"),Measured.GetSize());
    }
    if (!Bounds && Ref.GetSize().GetMax()>.01)
    {
        if (!AimOnly)
        {
            if (!Watch.Vertical.IsSet()) Watch.Vertical=Ref.GetSize().Y>Ref.GetSize().X;
            MeasureEnvelope(Projected,Ref,Metrics,Silhouette || Fine,Fine,Watch.Vertical);
            R->SetBoolField(TEXT("envelope_available"),R->HasField(TEXT("bow")));
            if (Indexed) MeasureWireContour(Projected,Faces,Ref,R,Watch.Vertical.GetValue());
            if (Indexed)
                Forms.Add(M,{Watch.Reference,Watch.Relative,Watch.Vertical,LocalExtent(M),MakeShared<FJsonObject>(*R)});
        }
        auto Pick=[&](const FString& Name,double U,double V)
        {
            const FVector2D Goal(Ref.Min.X+U*Ref.GetSize().X,Ref.Max.Y-V*Ref.GetSize().Y);
            int32 Best=0;
            double Distance=BIG_NUMBER;
            for (int32 I=0; I<Projected.Num(); ++I)
            {
                const auto& P=Projected[I];
                double D=FVector2D::DistSquared(Goal,{P.Y,P.Z});
                if (D<Distance) { Distance=D; Best=I; }
            }
            FSample::Vector(R,*Name,Points[Best]);
        };
        Pick(TEXT("left"),0,.5); Pick(TEXT("right"),1,.5); Pick(TEXT("occupied"),.5,.5);
        Pick(TEXT("top"),.5,0); Pick(TEXT("bottom"),.5,1);
        FString A,B;
        double U=0,V=0;
        if (Anchor.Split(TEXT(","),&A,&B) && LexTryParseString(U,*A) && LexTryParseString(V,*B)
            && U>=0 && U<=1 && V>=0 && V<=1) Pick(TEXT("aim_point"),U,V);
        else if (Anchor==TEXT("left") || Anchor==TEXT("right") || Anchor==TEXT("occupied")
            || Anchor==TEXT("top") || Anchor==TEXT("bottom"))
            R->SetArrayField(TEXT("aim_point"),R->GetArrayField(Anchor));
    }
    FBox2D Box(ForceInit);
    for (auto& P: Points)
    {
        P=View.UnrotateVector(P-Eye);
        if (P.X<=1. || Local.X<=1.)
        {
            R->SetBoolField(TEXT("in_frame"),false);
            return R;
        }
        P.Y*=Local.X/P.X;
        P.Z*=Local.X/P.X;
        Box+=FVector2D(P.Y,P.Z);
    }
    R->SetNumberField(TEXT("screen_width_cm"),Round(Box.GetSize().X));
    R->SetNumberField(TEXT("screen_height_cm"),Round(Box.GetSize().Y));
    // Project the camera-plane samples via UE (including constrained aspect ratio).
    const auto Project=[&](FVector2D P,FVector2D& Out){
        return PC->ProjectWorldLocationToScreen(Eye+View.RotateVector(FVector(Local.X,P.X,P.Y)),Out,true);
    };
    FVector2D TL,BR;
    int32 W=0,H=0;
    PC->GetViewportSize(W,H);
    if (W>0 && H>0 && Project({Box.Min.X,Box.Max.Y},TL) && Project({Box.Max.X,Box.Min.Y},BR))
    {
        FValues Screen;
        for (double V : {TL.X/W,TL.Y/H,BR.X/W,BR.Y/H})
            Screen.Add(MakeShared<FJsonValueNumber>(V));
        R->SetArrayField(TEXT("screen_bounds"),Screen);
        R->SetNumberField(TEXT("screen_x"),(TL.X+BR.X)/(2.*W));
        R->SetNumberField(TEXT("screen_y"),(TL.Y+BR.Y)/(2.*H));
        (AimOnly ? R : Metrics)->SetNumberField(TEXT("fill"),(BR.X-TL.X)/W);
        R->SetBoolField(TEXT("in_frame"),TL.X>=0 && TL.Y>=0 && BR.X<=W && BR.Y<=H);
    }
    return R;
}

static void MeasureEnvelope(const TArray<FVector>& Points,const FBox2D& Box,const FObject& R,bool Silhouette,bool Fine,TOptional<bool> Axis)
{
    const auto Round=[](double X){return FMath::RoundToDouble(X*100.)/100.;};
    const bool Vertical=Axis.Get(Box.GetSize().Y>Box.GetSize().X);
    const double Length=Vertical ? Box.GetSize().Y : Box.GetSize().X;
    if (Length<=.01) return;
    R->SetStringField(TEXT("axis"),Vertical ? TEXT("up") : TEXT("right"));
    // Vertex-weighted principal direction in the camera plane, modulo 180 degrees.
    FVector2D Mean(0,0);
    for (const auto& P:Points) Mean+=FVector2D(P.Y,P.Z);
    Mean/=double(Points.Num());
    double XX=0, XY=0, YY=0;
    const int Cols=Fine ? 48 : 24, Rows=Fine ? 20 : 10;
    int Lo[48],Hi[48];
    for (int I=0; I<Cols; ++I) { Lo[I]=Cols; Hi[I]=-1; }
    for (const auto& P:Points)
    {
        const double X=P.Y-Mean.X,Y=P.Z-Mean.Y;
        XX+=X*X; XY+=X*Y; YY+=Y*Y;
        if (!Silhouette) continue;
        const int Col=FMath::Clamp(FMath::RoundToInt((P.Y-Box.Min.X)*(Cols-1)/FMath::Max(.01,Box.GetSize().X)),0,Cols-1);
        const int Row=FMath::Clamp(FMath::RoundToInt((Box.Max.Y-P.Z)*(Rows-1)/FMath::Max(.01,Box.GetSize().Y)),0,Rows-1);
        const int Bin=Vertical ? Row : Col;
        const int Value=Vertical ? Col : Row;
        Lo[Bin]=FMath::Min(Lo[Bin],Value);
        Hi[Bin]=FMath::Max(Hi[Bin],Value);
    }
    if (FMath::Abs(XX-YY)+FMath::Abs(XY)>.001*(XX+YY))
        R->SetNumberField(TEXT("angle_deg"),Round(.5*FMath::RadiansToDegrees(FMath::Atan2(2.*XY,XX-YY))));
    if (Silhouette)
    {
        FValues Grid;
        for (int J=0; J<Rows; ++J)
        {
            FString Line;
            for (int I=0; I<Cols; ++I)
            {
                const int Bin=Vertical ? J : I;
                const int Value=Vertical ? I : J;
                Line.AppendChar(Value>=Lo[Bin] && Value<=Hi[Bin] ? '#' : '.');
            }
            Grid.Add(MakeShared<FJsonValueString>(Line));
        }
        R->SetArrayField(TEXT("silhouette"),Grid);
    }
    constexpr int N=11;
    double Low[N],High[N];
    for (int I=0; I<N; ++I) { Low[I]=BIG_NUMBER; High[I]=-BIG_NUMBER; }
    for (const auto& P: Points)
    {
        double T=Vertical ? (P.Z-Box.Min.Y)/Box.GetSize().Y : (P.Y-Box.Min.X)/Box.GetSize().X;
        int I=FMath::Clamp(FMath::RoundToInt(T*(N-1)),0,N-1);
        const double H=Vertical ? P.Y : P.Z;
        Low[I]=FMath::Min(Low[I],H);
        High[I]=FMath::Max(High[I],H);
    }
    FValues Line,Thickness;
    const auto Mid=[&](int I){return (Low[I]+High[I])*.5;};
    for (int I=0; I<N; ++I)
    {
        if (High[I]<Low[I])
        {
            Line.Add(MakeShared<FJsonValueNull>());
            Thickness.Add(MakeShared<FJsonValueNull>());
            continue;
        }
        double H=Mid(I)-FMath::Lerp(Mid(0),Mid(N-1),double(I)/(N-1));
        const double Span=High[I]-Low[I];
        if (I==0 || I==N-1) R->SetNumberField(I==0 ? TEXT("tip0") : TEXT("tip1"),Round(Span));
        if (I==N/2)
        {
            R->SetNumberField(TEXT("bow"),Round(H));
            R->SetNumberField(TEXT("mid"),Round(Span));
            // Signed inverse radius of a circular arc through the three bin centers.
            const double L=Length;
            const double D=Mid(N-1)-Mid(0);
            const double Chord2=L*L+D*D;
            const double A2=L*L*.25+FMath::Square(D*.5+H);
            const double B2=L*L*.25+FMath::Square(D*.5-H);
            R->SetNumberField(TEXT("curvature_per_cm"),2.*L*H/FMath::Sqrt(Chord2*A2*B2));
        }
        Line.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(H)));
        Thickness.Add(MakeShared<FJsonValueNumber>(FMath::RoundToDouble(High[I]-Low[I])));
    }
    R->SetNumberField(TEXT("aspect"),Box.GetSize().GetMax()/FMath::Max(.01,Box.GetSize().GetMin()));
    if (High[N/2]>=Low[N/2])
    {
        const double Bow=Mid(N/2)-(Mid(0)+Mid(N-1))*.5;
        R->SetNumberField(TEXT("bow_ratio"),FMath::Abs(Bow)/Length);
        const double Inner=Bow>=0 ? Low[N/2]-(Low[0]+Low[N-1])*.5 : (High[0]+High[N-1])*.5-High[N/2];
        R->SetNumberField(TEXT("concavity"),Inner/Length);
        const double Middle=High[N/2]-Low[N/2];
        if (Middle>.01) R->SetNumberField(TEXT("taper"),(High[0]-Low[0]+High[N-1]-Low[N-1])/(2.*Middle));
    }
    double Asym=0,Variation=0,Prev=0;
    bool Complete=true;
    for (int I=0; I<N; ++I) Complete &= High[I]>=Low[I];
    if (Complete)
    {
        for (int I=0; I<N; ++I)
        {
            Asym+=FMath::Abs(Low[I]-Low[N-1-I])+FMath::Abs(High[I]-High[N-1-I]);
            if (I>0 && I<N-1)
            {
                const double D=Mid(I-1)-2.*Mid(I)+Mid(I+1);
                if (I>1) Variation+=FMath::Abs(D-Prev);
                Prev=D;
            }
        }
        const double Asymmetry=Asym/(2.*N*FMath::Max(.01,Box.GetSize().GetMin()));
        R->SetNumberField(TEXT("asymmetry"),Asymmetry);
        R->SetNumberField(TEXT("symmetry"),1.-Asymmetry);
        R->SetNumberField(TEXT("roughness"),Variation/Length);
    }
    R->SetArrayField(TEXT("profile"),Line);
    R->SetArrayField(TEXT("thickness"),Thickness);
}

#if WITH_DEV_AUTOMATION_TESTS
bool CheckWireEnvelope()
{
    // An asymmetric test would expose swapped screen axes. Use different end widths.
    for (bool Vertical:{false,true})
    {
        TArray<FVector> Points;
        FBox2D Box(ForceInit);
        for (int I=0; I<=10; ++I)
        for (int Sign:{-1,1})
        {
            const double X=I*10, Y=(I==5 ? 10 : 0)+Sign*(I==0 ? 1 : I==10 ? 2 : 4);
            const FVector P(100,Vertical ? Y : X,Vertical ? X : Y);
            Points.Add(P);
            Box+=FVector2D(P.Y,P.Z);
        }
        auto R=Status(TEXT("ok"));
        MeasureEnvelope(Points,Box,R,true);
        if (R->GetNumberField(TEXT("tip0"))!=2 || R->GetNumberField(TEXT("tip1"))!=4 ||
            R->GetNumberField(TEXT("mid"))!=8 || R->GetNumberField(TEXT("bow"))!=10 ||
            !FMath::IsNearlyEqual(R->GetNumberField(TEXT("bow_ratio")),.1,.00001) ||
            R->GetNumberField(TEXT("taper"))!=.375 || R->GetNumberField(TEXT("concavity"))<=0 ||
            R->GetNumberField(TEXT("roughness"))<=0 || R->GetNumberField(TEXT("symmetry"))>=1 ||
            !FMath::IsNearlyEqual(R->GetNumberField(TEXT("asymmetry")),1.-R->GetNumberField(TEXT("symmetry")),.000001) ||
            !FMath::IsNearlyEqual(R->GetNumberField(TEXT("curvature_per_cm")),1./130.,.000001) ||
            R->GetArrayField(TEXT("silhouette")).Num()!=10 ||
            R->GetArrayField(TEXT("silhouette"))[0]->AsString().Len()!=24) return false;
        MeasureEnvelope(Points,Box,R,true,true);
        if (R->GetArrayField(TEXT("silhouette")).Num()!=20 ||
            R->GetArrayField(TEXT("silhouette"))[0]->AsString().Len()!=48) return false;
    }
    return true;
}
#endif
}
