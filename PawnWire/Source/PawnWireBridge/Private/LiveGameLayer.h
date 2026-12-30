// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "Engine/GameViewportClient.h"
#include "Layout/Children.h"
#include "Misc/EngineVersionComparison.h"
#include "Slate/SGameLayerManager.h"
#include "Widgets/SViewport.h"

namespace PawnWire
{
inline TSharedPtr<SWidget> GameLayerWidget(UGameViewportClient* Viewport)
{
    if (!Viewport) return {};
    const auto Manager=Viewport->GetGameLayerManager();
    if (!Manager) return {};
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    // Stock 5.7 PIE installs the layer directly or inside the viewport overlay.
    // Never fall back to the viewport or descend into neighboring editor UI.
    const auto Widget=Viewport->GetGameViewportWidget();
    if (!Widget) return {};
    const auto Content=Widget->GetContent();
    if (!Content) return {};
    if (Content->GetType()==TEXT("SGameLayerManager")) return Content;
    if (Content->GetType()!=TEXT("SOverlay")) return {};
    TSharedPtr<SWidget> Found;
    auto* Children=Content->GetChildren();
    for (int32 I=0;Children && I<Children->Num();++I)
    {
        const auto Child=Children->GetChildAt(I);
        if (Child->GetType()!=TEXT("SGameLayerManager")) continue;
        if (Found) return {};
        Found=Child;
    }
    return Found;
#else
    return Manager->AsWidget();
#endif
}
}
