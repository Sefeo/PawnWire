// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PlayState.h"
class UMeshComponent;

namespace PawnWire
{
// The box of world bounds in the view, as fractions. Invalid when a corner is behind the camera.
FBox2D ProjectBounds(const FMatrix& ViewProjection,const FBoxSphereBounds& Bounds);
// Searches measure from the pawn, and from the camera when nothing is possessed.
FVector SearchOrigin(const APlayerController* PC,bool& FromCamera);
// The actors a search looks at: those of visible levels that have a root, are within Radius of From and of a
// class whose name holds Class. Never the pawn, a controller or a camera manager. False when some were not reached.
bool ActorsNear(const APlayerController* PC,const FVector& From,double Radius,const FString& Class,
    TFunctionRef<void(AActor* Actor,double Distance)> Found);

struct FLiveReads
{
    struct FRef { FString Id; TWeakObjectPtr<AActor> Actor; };
    struct FBaseline { FString Id, Fields; FObject Data; };
    TArray<FRef> Actors;
    TArray<FBaseline> Baselines;
    AActor* Resolve(const FString& Id) const;
    FObject Nearby(const FObject& Q, APlayerController* PC);
    // nearby --instances: the nearest instances of one instanced mesh.
    FObject Instances(const FObject& Q, APlayerController* PC);
    // inspect near: the values with a matching name on the player's pawn and on the actors around it.
    FObject Near(const FObject& Q,APlayerController* PC,const FString& Match,bool All);
    struct FFoundMesh { FString Id; TWeakObjectPtr<UMeshComponent> Mesh; TWeakObjectPtr<AActor> Owner; };
    TArray<FFoundMesh> Meshes;
    bool VisualObserved=false, VisualPartial=false;
    static TOptional<uint32> GeometrySignature(UMeshComponent* Mesh,int32 Limit);
    FValues RecentVisuals;
    FString LastAppearance;
    FString RememberMesh(UMeshComponent* Mesh);
    FString RememberActor(AActor* Actor);
    FObject FindFX(const FObject& Filter,APlayerController* PC);
    FObject Subject(UWorld* World, const struct FSubject& Ref);
    FObject Find(const FObject& Filter,APlayerController* PC,bool Select=false);
    FObject SelectMesh(const FObject& Q,APlayerController* PC,UMeshComponent*& Mesh);
    static bool Stand(ACharacter* Pawn,UMeshComponent* Mesh,double Offset,FVector& To,FVector& Aim);
    struct FMeshWatch
    {
        TWeakObjectPtr<UMeshComponent> Mesh;
        TWeakObjectPtr<AActor> Owner;
        FString Id, Lost;
        FVector InitialCenter=FVector::ZeroVector;
        FVector InitialSize=FVector::ZeroVector;
        TOptional<FQuat> Reference{};
        bool Relative=false;
        TOptional<bool> Vertical{};
        void Update();
    } Watch;
    double* ProjectionMs=nullptr;
    TArray<FVector>* WorldSamples=nullptr;
    FObject Shape(const FString& Id, APlayerController* PC,bool Silhouette=false,bool Fine=false,const FString& Reset={},const FString& Anchor={},bool AimOnly=false);
    static TArray<FVector> Interior(UMeshComponent* Mesh,const FVector& Eye,const FRotator& View);
    // The last form measured of a mesh, with the axes it was measured in, so that a later one can be compared.
    struct FForm { TOptional<FQuat> Reference{}; bool Relative=false; TOptional<bool> Vertical{}; FVector Local=FVector::ZeroVector; FObject Values; };
    TMap<TWeakObjectPtr<UMeshComponent>,FForm> Forms;
    // The form line of a mesh that a plan deformed. Start is its size before, when it was there before.
    FObject Form(UMeshComponent* Mesh,APlayerController* PC,const FVector* Start,const FVector& End);
    // Watch the mesh of a find handle. Returns why not, or nothing.
    FObject WatchHandle(const FString& Handle,APlayerController* PC);
    // What a picture shows of a target: in_view, cut_off, blocked_by=NAME and so on. Empty without a target.
    FString SightView(APlayerController* PC,AActor* Target,UMeshComponent* Mesh,const TOptional<FVector>& Point,int32 Instance) const;
    FObject Surfaces(const FObject& Q, ACharacter* Pawn, APlayerController* PC);
    FObject Object(const FString& Id);
    void Delta(const FObject& Q, const FObject& R, const FString& Fields);
};

struct FTraversal
{
    enum class EPhase { Start, Launch, Flight, Track, Use, Observe };
    EPhase Phase = EPhase::Start;
    TWeakObjectPtr<AActor> Goal;
    TWeakObjectPtr<UMeshComponent> AimMesh;
    TWeakObjectPtr<const UInputAction> Move, Look, Jump, Use;
    FKey Button, JumpButton;
    TWeakObjectPtr<UGameViewportClient> Route;
    bool JumpHeld = false, JumpReceived = false, JumpReleased = false;
    double LaunchTime = 0, HoldSeconds = 0, StrokePosition = 0;
    TArray<FVector> Waypoints;
    int32 Waypoint=0;
    bool Navigate=false, Routed=false;
    FVector2D Mouse=FVector2D::ZeroVector;
    TArray<FVector2D> Stroke;
    struct FOverlay
    {
        FKey Key;
        int Start=0, End=0;
        bool Down=false, Observed=false;
        TWeakObjectPtr<const UInputAction> Action;
        FVector2D Value=FVector2D::ZeroVector;
    };
    TArray<FOverlay> Overlays;
    int OverlayTick=0;
    bool SendOverlay(FOverlay& Item,bool Down);
    void ReleaseOverlays();
    int32 AxisEvents=0;
    bool Sending=false;
    bool Held = false, Received = false, Released = false, Air = false;
    double Range = 0, Tolerance = 2, PitchSign = 1, Offset = 0, Shift = 0;
    double Best = BIG_NUMBER, ProgressAt = 0, StartZ = 0, Rise = 0;
    int32 Stable = 0, Hold = 1;
    int64 Begin = 0;
    FVector Origin = FVector::ZeroVector, Reference = FVector::ZeroVector;
    FString Flag;
    FObject Result;
    FValues Evidence;
    bool Overflow=false, RequireHit=false, GuardAim=false;
    TOptional<FVector> InstanceAt;
    double CostUs=0, MaxUs=0;
    int32 Samples=0;
    TFunction<void()> OnInput;
    void Cost(double Start);
    TOptional<FRotator> Restore;
    TOptional<FVector> Place;          // aim --at: a world place in place of an actor.
    int32 Instance=INDEX_NONE;         // aim --instance, of the instanced mesh AimMesh.
    bool Chord=false;                  // A key with modifiers, which the editor must not see as its own shortcut.
    TOptional<double> PitchDegrees;
    double Fill=0, Margin=.025;
    bool AvoidPawn=false, AvoidHud=false, LookOnly=false;
    TArray<FVector2D> Labels;
    FString Anchor;
    TOptional<FVector> InteriorLocal; // Keep the chosen point through the turn.
    FLiveReads* Observer=nullptr;
    double LastDistance=-1, LastAngle=-1, LastShift=-1;
    double LastPitch=0, LastPitchError=0;
    FRotator Turned = FRotator::ZeroRotator;    // The view when it last turned, and when.
    double TurnedAt=-1;
    bool HasTurned=false;
    int32 DivergingTicks=0;
    void Sample(const struct FObservation& E, const FString& Owner);
    void Finalize();
    FString Prepare(const FObject& Q, const FLiveReads& Reads, const FCatalog& Catalog, bool PendingWatch, ACharacter* Pawn=nullptr);
    FString Step(ACharacter* Pawn, APlayerController* PC, UEnhancedPlayerInput* Input, int64 Tick);
    FString Observe(ACharacter* Pawn, int64 Tick);
    FString WhyNot(AActor* Target,FBox Box,const struct FHitResult& Hit,const FVector& Eye,const FVector& Dir) const;
    void Send(bool Down, bool Jumping=false);
};
}
