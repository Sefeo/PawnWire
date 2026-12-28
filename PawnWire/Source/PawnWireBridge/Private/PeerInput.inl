// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Included inside PawnWire. Bypass Slate routing and inject only into the bound player's input.
static int32 WheelSign(const FKey& Key)
{
    return Key==EKeys::MouseScrollUp ? 1 : Key==EKeys::MouseScrollDown ? -1 : 0;
}

bool FPeers::FLane::Uses(const FKey& K) const
{
    return K==Key || (WheelSign(Key) && K==EKeys::MouseWheelAxis) ||
        (Stroke.Num() && (K==EKeys::MouseX || K==EKeys::MouseY || K==EKeys::Mouse2D));
}

FString FPeers::FLane::Prepare(const FObject& Step,FNode& Node)
{
    Routed=true;
    Raw=Node.Raw;
    View=Node.World->GetGameViewport();
    if(!View.IsValid() || !View->Viewport) return TEXT("route_unavailable");
    const auto Route=Field(Step,TEXT("route"));
    Receipt->SetStringField(TEXT("route"),Route);
    if(Step->HasField(TEXT("duration_ms")) && !Integer(Step,TEXT("duration_ms"),1,10000,Duration))
        return TEXT("invalid_duration");
    if(Route==TEXT("wait"))
    {
        if(!Duration || Step->HasField(TEXT("key")) || Step->HasField(TEXT("segments"))) return TEXT("invalid_wait");
        Wait=true;
        Left=1;
        return {};
    }
    if(Route==TEXT("key") || Step->HasField(TEXT("key")))
    {
        const auto Name=Field(Step,TEXT("key"));
        auto* Found=PeerButtons().FindByPredicate([&](auto& K){return K.ToString()==Name;});
        if(!Found) return TEXT("invalid_key");
        Key=*Found;
        if(Raw->IsPressed(Key)) return TEXT("input_conflict");
        Receipt->SetStringField(TEXT("key"),Name);
    }
    if(Route==TEXT("key"))
    {
        if(Step->HasField(TEXT("segments")) || !Integer(Step,TEXT("ticks"),1,600,Left) ||
           (Duration && Left!=1) || (WheelSign(Key) && (Duration || Left!=1))) return TEXT("invalid_key");
    }
    else if(Route==TEXT("stroke"))
    {
        const FValues* Segments=nullptr;
        if(Duration || WheelSign(Key) || !Step->TryGetArrayField(TEXT("segments"),Segments) ||
            Segments->IsEmpty() || Segments->Num()>32) return TEXT("invalid_stroke");
        for(auto& Item:*Segments)
        {
            if(Item->Type!=EJson::Object) return TEXT("invalid_stroke");
            auto S=Item->AsObject();
            double X,Y;
            int32 Ticks;
            if(!Integer(S,TEXT("ticks"),1,600,Ticks) || Left+Ticks>600 ||
                !S->HasTypedField<EJson::Number>(TEXT("x")) || !S->HasTypedField<EJson::Number>(TEXT("y")) ||
                !S->TryGetNumberField(TEXT("x"),X) || !S->TryGetNumberField(TEXT("y"),Y) ||
                !FMath::IsFinite(X) || !FMath::IsFinite(Y) || FMath::Abs(X)>500 || FMath::Abs(Y)>500)
                return TEXT("invalid_stroke");
            Stroke.Add(FSegment{float(X),float(Y),Ticks});
            Left+=Ticks;
        }
    }
    else return TEXT("invalid_route");
    return {};
}

static FInputDeviceId PeerDevice()
{
    return IPlatformInputDeviceMapper::Get().GetDefaultInputDevice();
}

bool FPeers::FLane::Release()
{
    if(!Down) return true;
    Down=false;
    // The player input is gone, as when the player left, so nothing is held any more.
    if(!Raw.IsValid()) return true;
    // A focus flush has already queued a release. Never synthesize a second one.
    if(Observed && !Raw->IsPressed(Key)) return true;
    Raw->InputKey(FInputKeyEventArgs(View.IsValid()?View->Viewport:nullptr,PeerDevice(),Key,IE_Released,0.f,false,FPlatformTime::Cycles64()));
    return true;
}

FString FPeers::FLane::Send(double Now,double Origin,float Dt)
{
    if(!View.IsValid() || !View->Viewport) return TEXT("route_unavailable");
    const bool Initial=PressedAt<0;
    if(Initial)
    {
        PressedAt=Now;
        Receipt->SetNumberField(TEXT("injected_ms"),Now-Origin);
    }
    Injected=true;
    if(Wait) return {};
    auto Axis=[&](FKey K,float Amount){
        Raw->InputKey(FInputKeyEventArgs(View->Viewport,PeerDevice(),K,Amount,Dt,1,FPlatformTime::Cycles64()));
    };
    if(Key.IsValid())
    {
        if(Initial)
        {
            if(Raw->IsPressed(Key)) return TEXT("input_conflict");
            Down=true;
            Raw->InputKey(FInputKeyEventArgs(View->Viewport,PeerDevice(),Key,IE_Pressed,1.f,false,FPlatformTime::Cycles64()));
            if(int32 Sign=WheelSign(Key)) Axis(EKeys::MouseWheelAxis,float(Sign));
        }
        else if(!Raw->IsPressed(Key)) return TEXT("hold_interrupted");
        else if(Releasing || (Duration && Now-PressedAt>=Duration))
        {
            Releasing=true;
            if(!Release()) return TEXT("release_unavailable");
            Receipt->SetNumberField(TEXT("held_ms"),Now-PressedAt);
            return {};
        }
    }
    if(Stroke.Num())
    {
        const auto& S=Stroke[Segment];
        Axis(EKeys::MouseX,S.X);
        Axis(EKeys::MouseY,S.Y);
    }
    return {};
}

FString FPeers::FLane::Observe(double Now,double Origin)
{
    if(Wait)
    {
        if(Now-PressedAt>=Duration) Left=0;
        return {};
    }
    if(Releasing)
    {
        if(Raw->IsPressed(Key) || !Raw->WasJustReleased(Key)) return TEXT("release_unobserved");
        Receipt->SetNumberField(TEXT("released_ms"),Now-Origin);
        Left=0;
        return {};
    }
    if(Key.IsValid())
    {
        if(!Raw->IsPressed(Key) || Raw->WasJustReleased(Key) || (Raw->WasJustPressed(Key)!=(Observed==0)))
            return Observed ? TEXT("hold_interrupted") : TEXT("input_unobserved");
        if(int32 Sign=WheelSign(Key))
            if(Sign*Raw->GetRawKeyValue(EKeys::MouseWheelAxis)<=0) return TEXT("wheel_unobserved");
    }
    if(Stroke.Num())
    {
        auto& S=Stroke[Segment];
        if((S.X && S.X*Raw->GetRawKeyValue(EKeys::MouseX)<=0) ||
           (S.Y && S.Y*Raw->GetRawKeyValue(EKeys::MouseY)<=0)) return TEXT("axis_unobserved");
        if(!--S.Ticks) ++Segment;
    }
    ++Observed;
    if(!Duration && --Left==0 && Down)
    {
        // Keep the lane reserved until a distinct tick confirms release.
        Releasing=true;
        Left=1;
    }
    Receipt->SetNumberField(TEXT("observed_ticks"),Observed);
    return {};
}
