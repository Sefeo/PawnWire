// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Game menus built from real UMG widgets at run time. Used by tests/menus_live.py.
// The log names events only. Typed text is compared by hash and never written anywhere.
static TArray<FString> GMenuLog;
static TWeakObjectPtr<UPawnWireMenuWidget> GMainMenu, GPauseMenu, GHud, GExtra;
static TSharedPtr<SWindow> GEditorField;

static UPawnWireMenuPress* MenuHandler(UPawnWireMenuWidget* Menu,APlayerController* PC,const FString& Name)
{
    auto* Handler=NewObject<UPawnWireMenuPress>(Menu);
    Handler->Name=Name;
    Handler->Owner=PC;
    Menu->Handlers.Add(Handler);
    return Handler;
}

template<class T> static T* MenuPart(UPawnWireMenuWidget* Menu,UPanelWidget* Parent,const FName Name=NAME_None)
{
    T* Widget=Menu->WidgetTree->ConstructWidget<T>(T::StaticClass(),Name);
    if (Parent) Parent->AddChild(Widget);
    return Widget;
}

static UTextBlock* MenuText(UPawnWireMenuWidget* Menu,UPanelWidget* Parent,const FString& Text)
{
    auto* Block=MenuPart<UTextBlock>(Menu,Parent);
    Block->SetText(FText::FromString(Text));
    return Block;
}

static UButton* MenuButton(UPawnWireMenuWidget* Menu,APlayerController* PC,UPanelWidget* Parent,const FName Name,
    const FString& Label,const FString& Event)
{
    auto* Button=MenuPart<UButton>(Menu,Parent,Name);
    if (!Label.IsEmpty()) MenuText(Menu,Button,Label);
    else MenuPart<USpacer>(Menu,Button)->SetSize(FVector2D(24,16));
    Button->OnClicked.AddDynamic(MenuHandler(Menu,PC,Event),&UPawnWireMenuPress::Press);
    return Button;
}

static USizeBox* MenuSized(UPawnWireMenuWidget* Menu,UPanelWidget* Parent,float Width,float Height=0)
{
    auto* Box=MenuPart<USizeBox>(Menu,Parent);
    Box->SetWidthOverride(Width);
    if (Height>0) Box->SetHeightOverride(Height);
    return Box;
}

// A CommonUI button, made here so that the test host needs no asset and no CommonUI dependency.
static UClass* CommonButtonClass()
{
    static TWeakObjectPtr<UClass> Made;
    if (Made.IsValid()) return Made.Get();
    UClass* Parent=LoadClass<UUserWidget>(nullptr,TEXT("/Script/CommonUI.CommonButtonBase"),nullptr,LOAD_NoWarn|LOAD_Quiet);
    UClass* Kind=LoadClass<UBlueprint>(nullptr,TEXT("/Script/UMGEditor.WidgetBlueprint"));
    UClass* Generated=LoadClass<UBlueprintGeneratedClass>(nullptr,TEXT("/Script/UMG.WidgetBlueprintGeneratedClass"));
    if (!Parent || !Kind || !Generated) return nullptr;
    auto* Blueprint=FKismetEditorUtilities::CreateBlueprint(Parent,GetTransientPackage(),TEXT("PawnWireCommonButton"),
        BPTYPE_Normal,Kind,Generated);
    if (!Blueprint) return nullptr;
    Blueprint->AddToRoot();
    // The button takes its content from the designer tree. Without a root widget there is nothing to press.
    if (const auto* Property=FindFProperty<FObjectProperty>(Blueprint->GetClass(),TEXT("WidgetTree")))
        if (auto* Tree=Cast<UWidgetTree>(Property->GetObjectPropertyValue_InContainer(Blueprint)))
        {
            auto* Block=Tree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass(),TEXT("CommonText"));
            Block->SetText(FText::FromString(TEXT("Common Play")));
            Tree->RootWidget=Block;
        }
    FKismetEditorUtilities::CompileBlueprint(Blueprint,EBlueprintCompileOptions::SkipGarbageCollection);
    Made=Blueprint->GeneratedClass;
    return Made.Get();
}

static void CloseMenu(TWeakObjectPtr<UPawnWireMenuWidget>& Menu)
{
    if (Menu.IsValid()) Menu->RemoveFromParent();
    Menu.Reset();
}

static void PlayMode(APlayerController* PC)
{
    PC->SetInputMode(FInputModeGameOnly());
    PC->bShowMouseCursor=false;
}

static void MenuMode(APlayerController* PC,UWidget* Focus)
{
    FInputModeUIOnly Mode;
    if (Focus) Mode.SetWidgetToFocus(Focus->TakeWidget());
    PC->SetInputMode(Mode);
    PC->bShowMouseCursor=true;
}

static void PauseMenu(APlayerController* PC)
{
    if (GPauseMenu.IsValid()) return;
    UGameplayStatics::SetGamePaused(PC,true);
    auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
    auto* Column=MenuPart<UVerticalBox>(Menu,nullptr);
    Menu->WidgetTree->RootWidget=Column;
    MenuText(Menu,Column,TEXT("Paused"));
    auto* Resume=MenuButton(Menu,PC,MenuSized(Menu,Column,200),TEXT("ResumeButton"),TEXT("Resume"),TEXT("resume"));
    MenuButton(Menu,PC,MenuSized(Menu,Column,200),TEXT("OptionsButton"),TEXT("Options"),TEXT("options"));
    MenuButton(Menu,PC,MenuSized(Menu,Column,200),TEXT("LevelButton"),TEXT("Open Level"),TEXT("level"));
    Menu->AddToViewport(20);
    GPauseMenu=Menu;
    MenuMode(PC,Resume);
}

// Escape and P open the pause menu, as a game would bind them.
static void MenuKeys(APlayerController* PC)
{
    auto* Input=NewObject<UInputComponent>(PC);
    Input->RegisterComponent();
    for (const FKey& Key:{EKeys::Escape,EKeys::P})
    {
        FInputKeyBinding Binding(FInputChord(Key),IE_Pressed);
        Binding.bExecuteWhenPaused=true;
        Binding.KeyDelegate.GetDelegateForManualSet().BindLambda([Weak=TWeakObjectPtr<APlayerController>(PC)]
        {
            if (Weak.IsValid()) { GMenuLog.Add(TEXT("pausekey")); PauseMenu(Weak.Get()); }
        });
        Input->KeyBindings.Add(Binding);
    }
    PC->PushInputComponent(Input);
}

// A button over the running game, where the viewport may hold the mouse.
static void GameHud(APlayerController* PC)
{
    auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
    auto* Layer=MenuPart<UOverlay>(Menu,nullptr);
    Menu->WidgetTree->RootWidget=Layer;
    auto* Button=MenuButton(Menu,PC,Layer,TEXT("HudButton"),TEXT("Map"),TEXT("hud"));
    auto* Slot=CastChecked<UOverlaySlot>(Button->Slot);
    Slot->SetHorizontalAlignment(HAlign_Right);
    Slot->SetVerticalAlignment(VAlign_Top);
    Menu->AddToViewport(5);
    GHud=Menu;
}

static void MainMenu(APlayerController* PC)
{
    CloseMenu(GMainMenu);
    CloseMenu(GPauseMenu);
    CloseMenu(GHud);
    GMenuLog.Reset();
    if (APawn* Body=PC->GetPawn()) Body->Destroy();
    // Made first: compiling a class must not happen while a menu is half built.
    UClass* CommonClass=CommonButtonClass();
    auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
    auto* Columns=MenuPart<UHorizontalBox>(Menu,nullptr);
    Menu->WidgetTree->RootWidget=Columns;

    auto* Left=MenuPart<UVerticalBox>(Menu,MenuSized(Menu,Columns,220));
    MenuText(Menu,Left,TEXT("Main Menu"));
    auto* Name=MenuPart<UEditableTextBox>(Menu,Left,TEXT("PlayerName"));
    Name->OnTextCommitted.AddDynamic(MenuHandler(Menu,PC,TEXT("name")),&UPawnWireMenuPress::Committed);
    auto* Password=MenuPart<UEditableTextBox>(Menu,Left,TEXT("PasswordBox"));
    Password->SetIsPassword(true);
    Password->SetText(FText::FromString(TEXT("hunter2secret")));
    auto* Row=MenuPart<UHorizontalBox>(Menu,Left);
    MenuPart<UCheckBox>(Menu,Row,TEXT("HardMode"))->OnCheckStateChanged.AddDynamic(
        MenuHandler(Menu,PC,TEXT("check")),&UPawnWireMenuPress::Checked);
    MenuText(Menu,Row,TEXT("Hard mode"));
    MenuPart<USlider>(Menu,Left,TEXT("Volume"))->SetValue(0);
    auto* Combo=MenuPart<UComboBoxString>(Menu,Left,TEXT("Difficulty"));
    Combo->AddOption(TEXT("Easy"));
    Combo->AddOption(TEXT("Hard"));
    Combo->SetSelectedOption(TEXT("Easy"));

    auto* Short=MenuSized(Menu,Columns,160,150);
    // A row stretches its columns to full height, which would show every entry at once.
    CastChecked<UHorizontalBoxSlot>(Short->Slot)->SetVerticalAlignment(VAlign_Top);
    auto* List=MenuPart<UScrollBox>(Menu,Short,TEXT("Levels"));
    for (int32 I=1; I<=30; ++I)
        MenuButton(Menu,PC,List,*FString::Printf(TEXT("Item_%d"),I),FString::Printf(TEXT("Item %d"),I),
            FString::Printf(TEXT("item:%d"),I));

    auto* Right=MenuPart<UVerticalBox>(Menu,MenuSized(Menu,Columns,200));
    MenuButton(Menu,PC,Right,TEXT("DisabledButton"),TEXT("Disabled"),TEXT("disabled"))->SetIsEnabled(false);
    auto* Stack=MenuPart<UOverlay>(Menu,Right);
    MenuButton(Menu,PC,Stack,TEXT("CoveredButton"),TEXT("Covered"),TEXT("covered"));
    auto* Cover=MenuPart<UBorder>(Menu,Stack);
    Cover->SetBrushColor(FLinearColor(0,0,0,.4f));
    auto* Slot=CastChecked<UOverlaySlot>(Cover->Slot);
    Slot->SetHorizontalAlignment(HAlign_Fill);
    Slot->SetVerticalAlignment(VAlign_Fill);
    MenuButton(Menu,PC,Right,TEXT("TwinA"),TEXT("Twin"),TEXT("twin_a"));
    MenuButton(Menu,PC,Right,TEXT("TwinB"),TEXT("Twin"),TEXT("twin_b"));
    MenuButton(Menu,PC,Right,TEXT("IconButton"),FString(),TEXT("icon"));
    UUserWidget* Common=nullptr;
    if (CommonClass)
    {
        Common=Menu->WidgetTree->ConstructWidget<UUserWidget>(CommonClass,TEXT("CommonPlay"));
        MenuSized(Menu,Right,120,30)->AddChild(Common);
    }
    MenuButton(Menu,PC,Right,TEXT("StartButton"),TEXT("Start Game"),TEXT("start"));

    Menu->AddToViewport(10);
    GMainMenu=Menu;
    // CommonUI wraps the designer tree in its button when the widget is made.
    if (Common && Common->WidgetTree)
        if (auto* Button=Cast<UButton>(Common->WidgetTree->RootWidget))
            Button->OnClicked.AddDynamic(MenuHandler(Menu,PC,TEXT("common")),&UPawnWireMenuPress::Press);
    // Many games focus the name field when the menu opens.
    MenuMode(PC,Name);
}

// A list view takes only a Blueprint class for its rows, so one is made here too.
static UClass* EntryRowClass()
{
    static TWeakObjectPtr<UClass> Made;
    if (Made.IsValid()) return Made.Get();
    UClass* Kind=LoadClass<UBlueprint>(nullptr,TEXT("/Script/UMGEditor.WidgetBlueprint"));
    UClass* Generated=LoadClass<UBlueprintGeneratedClass>(nullptr,TEXT("/Script/UMG.WidgetBlueprintGeneratedClass"));
    if (!Kind || !Generated) return nullptr;
    auto* Blueprint=FKismetEditorUtilities::CreateBlueprint(UPawnWireMenuEntry::StaticClass(),GetTransientPackage(),
        TEXT("PawnWireListRow"),BPTYPE_Normal,Kind,Generated);
    if (!Blueprint) return nullptr;
    Blueprint->AddToRoot();
    FKismetEditorUtilities::CompileBlueprint(Blueprint,EBlueprintCompileOptions::SkipGarbageCollection);
    Made=Blueprint->GeneratedClass;
    return Made.Get();
}

// A list view, a field of several lines and a field that only shows text.
static void ExtraMenu(APlayerController* PC)
{
    CloseMenu(GExtra);
    GMenuLog.Reset();
    UClass* RowClass=EntryRowClass();    // Made first, as the CommonUI class is.
    auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
    auto* Layer=MenuPart<UOverlay>(Menu,nullptr);
    Menu->WidgetTree->RootWidget=Layer;
    auto* Column=MenuPart<UVerticalBox>(Menu,Layer);
    auto* Slot=CastChecked<UOverlaySlot>(Column->Slot);
    Slot->SetHorizontalAlignment(HAlign_Right);
    Slot->SetVerticalAlignment(VAlign_Bottom);
    auto* List=MenuPart<UListView>(Menu,MenuSized(Menu,Column,220,120),TEXT("Rows"));
    // The class of the rows is a designer setting with no setter.
    if (const auto* Property=FindFProperty<FClassProperty>(UListViewBase::StaticClass(),TEXT("EntryWidgetClass")))
        Property->SetObjectPropertyValue_InContainer(List,RowClass);
    for (int32 I=1; I<=30; ++I) List->AddItem(MenuHandler(Menu,PC,FString::Printf(TEXT("row:%d"),I)));
    MenuPart<UMultiLineEditableTextBox>(Menu,MenuSized(Menu,Column,220,60),TEXT("Notes"));
    auto* Locked=MenuPart<UEditableTextBox>(Menu,MenuSized(Menu,Column,220),TEXT("Locked"));
    Locked->SetText(FText::FromString(TEXT("fixed")));
    Locked->SetIsReadOnly(true);
    Menu->AddToViewport(30);
    GExtra=Menu;
    MenuMode(PC,nullptr);
}

// More entries than one listing holds, each with a long label in another script. Two of them say the same.
static void LongMenu(APlayerController* PC)
{
    CloseMenu(GExtra);
    auto* Menu=CreateWidget<UPawnWireMenuWidget>(PC,UPawnWireMenuWidget::StaticClass());
    auto* Layer=MenuPart<UOverlay>(Menu,nullptr);
    Menu->WidgetTree->RootWidget=Layer;
    auto* Box=MenuSized(Menu,Layer,220,120);
    auto* Slot=CastChecked<UOverlaySlot>(Box->Slot);
    Slot->SetHorizontalAlignment(HAlign_Right);
    Slot->SetVerticalAlignment(VAlign_Bottom);
    auto* List=MenuPart<UScrollBox>(Menu,Box,TEXT("Long"));
    FString Pad;
    for (int32 I=0; I<70; ++I) Pad+=TCHAR(0x4E16);
    for (int32 I=1; I<=140; ++I)
        MenuButton(Menu,PC,List,*FString::Printf(TEXT("Long_%d"),I),
            I==60 || I==61 ? FString(TEXT("Same")) : FString::Printf(TEXT("Long %d "),I)+Pad,
            FString::Printf(TEXT("long:%d"),I));
    Menu->AddToViewport(30);
    GExtra=Menu;
    MenuMode(PC,nullptr);
}

bool UPawnWireMenuEntry::Initialize()
{
    // A list view gives its rows no player context, so NativeOnInitialized may never come.
    if (!Super::Initialize() || !WidgetTree || WidgetTree->RootWidget) return false;
    auto* Button=WidgetTree->ConstructWidget<UButton>(UButton::StaticClass(),TEXT("RowButton"));
    Button->AddChild(WidgetTree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass(),TEXT("RowText")));
    Button->OnClicked.AddDynamic(this,&UPawnWireMenuEntry::Press);
    WidgetTree->RootWidget=Button;
    return true;
}

void UPawnWireMenuEntry::NativeOnListItemObjectSet(UObject* ListItemObject)
{
    Item=Cast<UPawnWireMenuPress>(ListItemObject);
    if (Item.IsValid())
        if (auto* Text=Cast<UTextBlock>(WidgetTree->FindWidget(TEXT("RowText"))))
            Text->SetText(FText::FromString(TEXT("Row ")+Item->Name.RightChop(4)));
}

void UPawnWireMenuEntry::Press()
{
    if (Item.IsValid()) Item->Press();
}

void UPawnWireMenuPress::Press()
{
    GMenuLog.Add(Name);
    APlayerController* PC=Owner.Get();
    if (!PC) return;
    if (Name==TEXT("start"))
    {
        CloseMenu(GMainMenu);
        PC->GetWorld()->GetAuthGameMode()->RestartPlayer(PC);
        PlayMode(PC);
        MenuKeys(PC);
        GameHud(PC);
    }
    else if (Name==TEXT("resume"))
    {
        CloseMenu(GPauseMenu);
        UGameplayStatics::SetGamePaused(PC,false);
        PlayMode(PC);
    }
    else if (Name==TEXT("level")) UGameplayStatics::OpenLevel(PC,TEXT("/Engine/Maps/Entry"));
}

void UPawnWireMenuPress::Checked(bool bChecked)
{
    GMenuLog.Add(bChecked ? TEXT("check:1") : TEXT("check:0"));
}

void UPawnWireMenuPress::Committed(const FText&,ETextCommit::Type How)
{
    if (How==ETextCommit::OnEnter) GMenuLog.Add(TEXT("commit"));
}

static FString MenuFixture(UWorld* World,APlayerController* PC,const FString& Command)
{
    if (!PC) return TEXT("no_player");
    auto* View=World->GetGameViewport();
    if (!View || !View->GetGameViewportWidget()) return TEXT("no_viewport");
    auto& App=FSlateApplication::Get();
    const auto Widget=View->GetGameViewportWidget();
    if (Command==TEXT("menu_main")) { MainMenu(PC); return TEXT("ok"); }
    if (Command==TEXT("menu_log")) return FString::Join(GMenuLog,TEXT(","));
    if (Command==TEXT("menu_common")) return CommonButtonClass() ? TEXT("1") : TEXT("0");
    // Whether the name and password fields hold what the test expects, without sending either back.
    FString Expected;
    if (Command.Split(TEXT("menu_name:"),nullptr,&Expected) || Command==TEXT("menu_password"))
    {
        if (!GMainMenu.IsValid()) return TEXT("no_menu");
        const bool Password=Command==TEXT("menu_password");
        const auto* Box=Cast<UEditableTextBox>(GMainMenu->WidgetTree->FindWidget(
            Password ? TEXT("PasswordBox") : TEXT("PlayerName")));
        if (!Box) return TEXT("no_field");
        const FString Text=Box->GetText().ToString();
        if (Password) return Text==TEXT("hunter2secret") ? TEXT("kept") : TEXT("changed");
        return FMD5::HashAnsiString(*Text)==Expected ? TEXT("match") : TEXT("other");
    }
    if (Command==TEXT("menu_extra")) { ExtraMenu(PC); return TEXT("ok"); }
    if (Command==TEXT("menu_long")) { LongMenu(PC); return TEXT("ok"); }    // menu_extra_close closes it.
    if (Command==TEXT("menu_rows"))
    {
        const auto* List=GExtra.IsValid() ? Cast<UListView>(GExtra->WidgetTree->FindWidget(TEXT("Rows"))) : nullptr;
        return List ? FString::FromInt(List->GetDisplayedEntryWidgets().Num()) : TEXT("no_menu");
    }
    if (Command==TEXT("menu_extra_close")) { CloseMenu(GExtra); PlayMode(PC); App.SetUserFocus(0,Widget); return TEXT("ok"); }
    if (Command.Split(TEXT("menu_notes:"),nullptr,&Expected) || Command==TEXT("menu_locked"))
    {
        if (!GExtra.IsValid()) return TEXT("no_menu");
        if (Command==TEXT("menu_locked"))
        {
            const auto* Box=Cast<UEditableTextBox>(GExtra->WidgetTree->FindWidget(TEXT("Locked")));
            return Box && Box->GetText().ToString()==TEXT("fixed") ? TEXT("kept") : TEXT("changed");
        }
        const auto* Notes=Cast<UMultiLineEditableTextBox>(GExtra->WidgetTree->FindWidget(TEXT("Notes")));
        return Notes && FMD5::HashAnsiString(*Notes->GetText().ToString())==Expected ? TEXT("match") : TEXT("other");
    }
    // Something other than the game viewport holds the mouse.
    if (Command==TEXT("menu_other_captor"))
    {
        auto* Start=GMainMenu.IsValid() ? GMainMenu->WidgetTree->FindWidget(TEXT("StartButton")) : nullptr;
        const TSharedPtr<SWidget> Held=Start ? Start->GetCachedWidget() : nullptr;
        FWidgetPath Path;
        if (!Held || !App.GeneratePathToWidgetUnchecked(Held.ToSharedRef(),Path)) return TEXT("no_path");
        App.ProcessExternalReply(Path,FReply::Handled().CaptureMouse(Held.ToSharedRef()));
        return Held->HasMouseCapture() ? TEXT("1") : TEXT("0");
    }
    if (Command==TEXT("menu_release_pointer")) { App.ReleaseAllPointerCapture(); return TEXT("ok"); }
    if (Command==TEXT("menu_console") || Command==TEXT("menu_console_off"))
    {
        if (!View->ViewportConsole) return TEXT("no_console");
        View->ViewportConsole->FakeGotoState(Command==TEXT("menu_console") ? FName(TEXT("Typing")) : NAME_None);
        return TEXT("ok");
    }
    if (Command==TEXT("menu_hold_pointer"))
    {
        FWidgetPath Path;
        if (!App.GeneratePathToWidgetUnchecked(Widget.ToSharedRef(),Path)) return TEXT("no_path");
        App.ProcessExternalReply(Path,FReply::Handled().CaptureMouse(Widget.ToSharedRef()));
        return Widget->HasMouseCapture() ? TEXT("1") : TEXT("0");
    }
    if (Command==TEXT("menu_pointer")) return Widget->HasMouseCapture() ? TEXT("1") : TEXT("0");
    // Someone typing in an editor window of their own.
    if (Command==TEXT("menu_editor_field"))
    {
        const TSharedRef<SEditableTextBox> Field=SNew(SEditableTextBox);
        GEditorField=SNew(SWindow).ClientSize(FVector2D(240,60))[Field];
        App.AddWindow(GEditorField.ToSharedRef());
        App.SetKeyboardFocus(Field);
        return TEXT("ok");
    }
    if (Command==TEXT("menu_editor_close"))
    {
        if (GEditorField) App.DestroyWindowImmediately(GEditorField.ToSharedRef());
        GEditorField.Reset();
        App.SetUserFocus(0,Widget);
        return TEXT("ok");
    }
    // What raw Escape does without the Bridge's guard. It may end Play, so no test list uses it.
    if (Command==TEXT("menu_raw_escape"))
    {
        View->InputKey(FInputKeyEventArgs::CreateSimulated(EKeys::Escape,IE_Pressed,1.f,1,
            FInputDeviceId::CreateFromInternalId(0),false,View->Viewport));
        return TEXT("ok");
    }
    return TEXT("unknown_menu_command");
}
