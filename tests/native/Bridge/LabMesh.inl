// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "Traversal.h"
#include "PlayState.h"
#include "Components/CapsuleComponent.h"
#include "LiveDelta.h"
#include "UObject/StructOnScope.h"

namespace LabMesh
{
using UE::Geometry::FDynamicMesh3;
static TWeakObjectPtr<AActor> Owner;
static TWeakObjectPtr<UDynamicMeshComponent> Cut;
static TWeakObjectPtr<UMeshComponent> Sections;
static int Attacks=0;
static TWeakObjectPtr<AActor> Wall;

// Scale Y by two on the component. Nudge odd stations off the envelope's bin boundaries.
static FVector Point(int I,int Side)
{
    const double Y=10*I+(I%2)*(I<10 ? 1 : -1);
    return FVector(0,Y/2,40-.4*(I-10)*(I-10)+Side*4);
}

static void Strip(UDynamicMeshComponent* Part,int Last,bool Sparse)
{
    FDynamicMesh3 Mesh;
    if (Sparse) Mesh.AppendVertex(FVector::ZeroVector);
    for (int I=0; I<=Last; ++I)
        for (int Side:{-1,1}) Mesh.AppendVertex(Point(I,Side));
    if (Sparse) Mesh.RemoveVertex(0);
    for (int I=Last-1; I>=0; --I)
    {
        const int A=2*I+int(Sparse);
        Mesh.AppendTriangle(A,A+2,A+3);
        Mesh.AppendTriangle(A,A+3,A+1);
    }
    Part->SetMesh(MoveTemp(Mesh));
}

// Call the stock optional plugin through its reflected Blueprint functions.
static bool Section(UMeshComponent* Part,int Index,int First,int Last,int Repeats=1)
{
    UFunction* Fn=Part->FindFunction(TEXT("CreateMeshSection"));
    if (!Fn) return false;
    FStructOnScope Args(Fn);
    auto* Data=Args.GetStructMemory();
    auto* Id=FindFProperty<FIntProperty>(Fn,TEXT("SectionIndex"));
    auto* V=FindFProperty<FArrayProperty>(Fn,TEXT("Vertices"));
    auto* T=FindFProperty<FArrayProperty>(Fn,TEXT("Triangles"));
    if (!Id || !V || !T) return false;
    Id->SetPropertyValue_InContainer(Data,Index);
    auto& Positions=*V->ContainerPtrToValuePtr<TArray<FVector>>(Data);
    auto& Faces=*T->ContainerPtrToValuePtr<TArray<int32>>(Data);
    for (int I=First; I<=Last; ++I)
        for (int Side:{-1,1}) Positions.Add(Point(I,Side));
    for (int Copy=0; Copy<Repeats; ++Copy)
        for (int A=0; A<2*(Last-First); A+=2)
            Faces.Append({A,A+2,A+3,A,A+3,A+1});
    Part->ProcessEvent(Fn,Data);
    return true;
}

static FString Json(const PawnWire::FObject& R)
{
    FString Out;
    FJsonSerializer::Serialize(R.ToSharedRef(),TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out));
    return Out;
}

static FString Run(UWorld* World,APlayerController* PC,const FString& Op)
{
    using namespace PawnWire;
    if (Op==TEXT("clear"))
    {
        if (Owner.IsValid() && Owner->GetWorld()==World) Owner->Destroy();
        if (Wall.IsValid() && Wall->GetWorld()==World) Wall->Destroy();
        Wall.Reset(); Owner.Reset(); Cut.Reset(); Sections.Reset();
        return TEXT("ok");
    }
    if (Op==TEXT("attacks")) return FString::FromInt(Attacks);
    if (Op.StartsWith(TEXT("copies_")) && Owner.IsValid())
    {
        auto* Many=Owner->FindComponentByClass<UInstancedStaticMeshComponent>();
        if (!Many) return TEXT("missing");
        FTransform At;
        if (Op==TEXT("copies_remove")) Many->RemoveInstance(0);
        else if (Many->GetInstanceTransform(0,At,true))
        {
            if (Op==TEXT("copies_duplicate")) Many->AddInstance(At,true);
            else { At.AddToTranslation(FVector(300,0,0)); Many->UpdateInstanceTransform(0,At,true,true); }
        }
        return TEXT("ok");
    }
    if (Op.StartsWith(TEXT("aim_")) || Op.StartsWith(TEXT("slope_")))
    {
        if (Owner.IsValid()) return TEXT("already_spawned");
        auto* Viewport=World->GetGameViewport();
        if (!Viewport) return TEXT("no_viewport");
        Owner=World->SpawnActor<AActor>();
        if (!Owner.IsValid()) return TEXT("spawn_failed");
        Attacks=0;
        Viewport->OnInputKey().AddWeakLambda(Owner.Get(),[](const FInputKeyEventArgs& Args)
        {
            if (Args.Event==IE_Pressed && Args.Key==EKeys::J) ++Attacks;
        });
        if (Op.StartsWith(TEXT("slope_")))
        {
            auto* Character=Cast<ACharacter>(PC->GetPawn());
            if (!Character) return TEXT("no_character");
            const auto* Capsule=Character->GetCapsuleComponent();
            const FVector Base=Character->GetActorLocation()+FVector(0,0,3000);
            auto Block=[](FVector At,FRotator Rotation,FVector Scale)
            {
                auto* Part=NewObject<UStaticMeshComponent>(Owner.Get());
                Part->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
                Part->SetCollisionProfileName(TEXT("BlockAll"));
                Part->SetWorldTransform(FTransform(Rotation,At,Scale));
                Part->RegisterComponent();
            };
            Block(Base,FRotator(FCString::Atoi(*Op.Mid(6)),0,0),FVector(8,8,.2));
            const double Radius=Capsule->GetScaledCapsuleRadius();
            const double Half=Capsule->GetScaledCapsuleHalfHeight();
            if (Op.EndsWith(TEXT("_side")))
                Block(Base+FVector(Radius+50-5,0,10+Half),FRotator::ZeroRotator,FVector(1,1,2));
            auto R=MakeShared<FJsonObject>();
            FSample::Vector(R,TEXT("center"),Base);
            R->SetNumberField(TEXT("half"),Half);
            R->SetNumberField(TEXT("radius"),Radius);
            return Json(R);
        }
        FVector Eye;
        FRotator View;
        PC->GetPlayerViewPoint(Eye,View);
        const FRotator Aim(12,View.Yaw+18,0);
        const FVector Center=Eye+Aim.Vector()*950;
        if (Op==TEXT("aim_instances"))
        {
            auto* Many=NewObject<UInstancedStaticMeshComponent>(Owner.Get(),TEXT("LabCopies"));
            Many->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
            Many->SetCollisionProfileName(TEXT("BlockAll"));
            Many->RegisterComponent();
            Many->AddInstance(FTransform(Aim,Center,FVector(.6)),true);
            Many->AddInstance(FTransform(Aim,Eye+Aim.Vector()*700,FVector(2)),true);
            return TEXT("ok");
        }
        const double Angle=Op==TEXT("aim_left") ? -42 : Op==TEXT("aim_right") ? 42 : 0;
        const FQuat Facing=Aim.Quaternion()*FRotator(0,Angle,0).Quaternion();
        auto* Panel=NewObject<UDynamicMeshComponent>(Owner.Get(),TEXT("LabArch"));
        FDynamicMesh3 Mesh;
        for (int I=0; I<=20; ++I)
        {
            for (int Side:{-1,1})
            {
                const FVector P=Point(I,Side);
                Mesh.AppendVertex(FVector(0,3*(P.Y-50),3*(P.Z-20)));
            }
            const int K=2*I;
            if (!I) continue;
            // Dynamic mesh collision flips normals. Wind the strip to face the eye.
            Mesh.AppendTriangle(K-2,K,K+1);
            Mesh.AppendTriangle(K-2,K+1,K-1);
        }
        Panel->SetMesh(MoveTemp(Mesh));
        Panel->SetCollisionProfileName(TEXT("BlockAll"));
        Panel->SetWorldTransform(FTransform(Facing,Center));
        Panel->RegisterComponent();
        Panel->EnableComplexAsSimpleCollision();
        if (Op==TEXT("aim_missing")) Panel->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        if (Op==TEXT("aim_wall") || Op==TEXT("aim_part"))
        {
            AActor* Blocker=Owner.Get();
            if (Op==TEXT("aim_wall"))
            {
                Blocker=World->SpawnActor<AActor>();
                Wall=Blocker;
            }
            auto* Block=NewObject<UStaticMeshComponent>(Blocker,TEXT("LabBlock"));
            Block->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
            Block->SetCollisionProfileName(TEXT("BlockAll"));
            Block->SetWorldTransform(FTransform(Aim,Eye+Aim.Vector()*700,FVector(.2,6,6)));
            Block->RegisterComponent();
            if (Op==TEXT("aim_part")) Block->SetHiddenInGame(true);
        }
        if (Op==TEXT("aim_loss"))
        {
            auto Timer=MakeShared<FTimerHandle>();
            const FRotator Initial=PC->GetControlRotation();
            World->GetTimerManager().SetTimer(*Timer,FTimerDelegate::CreateWeakLambda(Panel,[World,PC,Initial,Timer,Panel]()
            {
                if (!PC->GetControlRotation().Equals(Initial,1))
                {
                    Panel->SetCollisionEnabled(ECollisionEnabled::NoCollision);
                    World->GetTimerManager().ClearTimer(*Timer);
                }
            }),.01f,true);
        }
        return TEXT("ok");
    }
    if (Op==TEXT("spawn"))
    {
        if (Owner.IsValid()) return TEXT("already_spawned");
        FVector Eye;
        FRotator View;
        PC->GetPlayerViewPoint(Eye,View);
        const FVector Origin=Eye+View.RotateVector(FVector(750,-100,-20));
        Owner=World->SpawnActor<AActor>();
        if (!Owner.IsValid()) return TEXT("spawn_failed");
        auto Register=[&](UMeshComponent* M)
        {
            M->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            M->SetWorldTransform(FTransform(View,Origin,FVector(1,2,1)));
            M->RegisterComponent();
        };
        for (const TCHAR* Name:{TEXT("LabWhole"),TEXT("LabCut"),TEXT("LabCompact")})
        {
            auto* M=NewObject<UDynamicMeshComponent>(Owner.Get(),Name);
            const bool Sparse=M->GetName()==TEXT("LabCut");
            if (Sparse) Cut=M;
            Strip(M,M->GetName()==TEXT("LabCompact") ? 10 : 20,Sparse);
            Register(M);
        }
        auto* Debris=NewObject<UDynamicMeshComponent>(Owner.Get(),TEXT("LabDebris"));
        Strip(Debris,10,false);
        Register(Debris);
        World->GetGameViewport()->OnInputKey().AddWeakLambda(Debris,[Debris](const FInputKeyEventArgs& Args)
        {
            if (Args.Event!=IE_Pressed || !Cut.IsValid() || (Args.Key!=EKeys::J && Args.Key!=EKeys::K)) return;
            Cut->EditMesh([](FDynamicMesh3& Mesh)
            {
                for (int I=0; I<20; ++I) if (Mesh.IsTriangle(I)) Mesh.RemoveTriangle(I,false);
            });
            if (Args.Key==EKeys::K) Cut->SetVisibility(false);
            Strip(Debris,20,false);
            Debris->SetWorldScale3D(FVector(1,5,2));
            Debris->AddWorldOffset(FVector(0,200,250));
        });
        auto* Cube=NewObject<UStaticMeshComponent>(Owner.Get(),TEXT("LabCube"));
        Cube->SetStaticMesh(LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Cube.Cube")));
        Register(Cube);
        auto* Class=FindObject<UClass>(nullptr,TEXT("/Script/ProceduralMeshComponent.ProceduralMeshComponent"));
        if (!Class) return TEXT("no_procedural_mesh");
        Sections=NewObject<UMeshComponent>(Owner.Get(),Class,TEXT("LabSections"));
        if (!Section(Sections.Get(),0,0,5) || !Section(Sections.Get(),1,10,20) || !Section(Sections.Get(),2,5,10))
            return TEXT("missing_section_function");
        auto* Hide=Sections->FindFunction(TEXT("SetMeshSectionVisible"));
        if (!Hide) return TEXT("missing_visibility_function");
        FStructOnScope Args(Hide);
        auto* Id=FindFProperty<FIntProperty>(Hide,TEXT("SectionIndex"));
        if (!Id) return TEXT("missing_section_index");
        Id->SetPropertyValue_InContainer(Args.GetStructMemory(),1);
        Sections->ProcessEvent(Hide,Args.GetStructMemory());
        Register(Sections.Get());
        auto* Large=NewObject<UMeshComponent>(Owner.Get(),Class,TEXT("LabBudget"));
        if (!Section(Large,0,0,20,205)) return TEXT("budget_failed");
        Register(Large);
        auto R=MakeShared<FJsonObject>();
        FSample::Vector(R,TEXT("origin"),Origin);
        FSample::Vector(R,TEXT("right"),View.RotateVector(FVector::RightVector));
        FSample::Vector(R,TEXT("up"),View.RotateVector(FVector::UpVector));
        return Json(R);
    }
    if (!Owner.IsValid() || Owner->GetWorld()!=World || !Cut.IsValid() || !Sections.IsValid()) return TEXT("missing_mesh");
    FLiveReads Reads;
    auto Track=[&](UMeshComponent* M)
    {
        Reads.Watch={M,Owner.Get(),TEXT("w"),{},M->Bounds.Origin,2.*M->Bounds.BoxExtent};
        return Reads.Shape(TEXT("w"),PC);
    };
    if (Op==TEXT("malformed"))
    {
        // Corrupt a CPU index for exactly one synchronous read. Never submit it to the renderer.
        auto* Parts=FindFProperty<FArrayProperty>(Sections->GetClass(),TEXT("ProcMeshSections"));
        if (!Parts) return TEXT("missing_parts");
        FScriptArrayHelper Array(Parts,Parts->ContainerPtrToValuePtr<void>(Sections.Get()));
        auto* Part=CastField<FStructProperty>(Parts->Inner);
        auto* Indices=Part ? FindFProperty<FArrayProperty>(Part->Struct,TEXT("ProcIndexBuffer")) : nullptr;
        if (!Indices || Array.Num()!=3) return TEXT("missing_indices");
        auto& Buffer=*Indices->ContainerPtrToValuePtr<TArray<uint32>>(Array.GetRawPtr(2));
        if (Buffer.IsEmpty()) return TEXT("missing_triangle");
        TGuardValue<uint32> Invalid(Buffer[0],MAX_uint32);
        return Json(Track(Sections.Get()));
    }
    if (Op==TEXT("cut") || Op==TEXT("empty"))
    {
        auto* M=Cut.Get();
        auto R=MakeShared<FJsonObject>();
        R->SetObjectField(TEXT("before"),Track(M));
        const FVector Start=LocalExtent(M);
        auto Hash=[&](){return FLiveReads::GeometrySignature(M,4096).Get(0);};
        R->SetNumberField(TEXT("hash_before"),Hash());
        M->EditMesh([&](FDynamicMesh3& Mesh)
        {
            const int First=Op==TEXT("cut") ? 0 : 20;
            for (int Id=First; Id<First+20; ++Id)
                if (Mesh.IsTriangle(Id)) Mesh.RemoveTriangle(Id,false);
        });
        R->SetNumberField(TEXT("hash_after"),Hash());
        R->SetObjectField(TEXT("aim"),Reads.Shape(TEXT("w"),PC,false,false,{},TEXT("right"),true));
        R->SetObjectField(TEXT("form"),Reads.Form(M,PC,&Start,LocalExtent(M)));
        M->ProcessMesh([&](const FDynamicMesh3& Mesh)
        {
            R->SetNumberField(TEXT("stored"),Mesh.VertexCount());
            R->SetNumberField(TEXT("remaining"),Mesh.TriangleCount());
            R->SetBoolField(TEXT("sparse"),!Mesh.IsCompactV());
        });
        return Json(R);
    }
    return TEXT("unknown_mesh_op");
}
}
