function _WinGetFileAttributes(const Path: String): Integer;
  external 'GetFileAttributesW@kernel32.dll stdcall';

{ Shared, deliberately conservative filesystem cleanup for upgrades/uninstalls. }
function _Canonical(const Value: String): String;
begin
  Result := RemoveBackslashUnlessRoot(ExpandFileName(Trim(Value)));
end;

function _SafeDirectory(const Value: String): Boolean;
var
  Current, Parent: String;
  Attributes: Integer;
begin
  Result := False;
  if (Length(Value) < 4) or (Copy(Value, 2, 2) <> ':\') then Exit;
  Current := _Canonical(Value);
  if Length(Current) <= 3 then Exit;
  while Length(Current) > 3 do
  begin
    Attributes := _WinGetFileAttributes(Current);
    if (Attributes <> -1) and ((Attributes and $400) <> 0) then Exit;
    Parent := ExtractFileDir(Current);
    if CompareText(Current, Parent) = 0 then Exit;
    Current := Parent;
  end;
  Result := True;
end;

function _Inside(const Path, Root: String): Boolean;
begin
  Result := CompareText(Copy(_Canonical(Path), 1, Length(AddBackslash(_Canonical(Root)))),
    AddBackslash(_Canonical(Root))) = 0;
end;

function _ValidateTree(const Root: String): Boolean;
var
  Entry: TFindRec;
  Path: String;
begin
  Result := _SafeDirectory(Root);
  if not Result or not DirExists(Root) then Exit;
  if FindFirst(AddBackslash(Root) + '*', Entry) then
  begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then
        begin
          Path := AddBackslash(Root) + Entry.Name;
          if not _Inside(Path, Root) or ((Entry.Attributes and $400) <> 0) then
          begin Result := False; Exit; end;
          if ((Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and not _ValidateTree(Path) then
          begin Result := False; Exit; end;
        end;
      until not FindNext(Entry);
    finally FindClose(Entry); end;
  end;
end;

{ In dedicated app data, remove a link itself and never visit its target. }
function _UnlinkOwnedReferences(const Root: String): Boolean;
var
  Entry: TFindRec;
  Path: String;
begin
  Result := _SafeDirectory(Root);
  if not Result or not DirExists(Root) then Exit;
  if FindFirst(AddBackslash(Root) + '*', Entry) then
  begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then
        begin
          Path := AddBackslash(Root) + Entry.Name;
          if not _Inside(Path, Root) then begin Result := False; Exit; end;
          if (Entry.Attributes and $400) <> 0 then
          begin
            if (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then Result := RemoveDir(Path)
            else Result := DeleteFile(Path);
            if not Result then Exit;
          end
          else if (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
            if not _UnlinkOwnedReferences(Path) then begin Result := False; Exit; end;
        end;
      until not FindNext(Entry);
    finally FindClose(Entry); end;
  end;
end;

function _DeleteOwnedTree(const Root: String): Boolean;
var
  Entry: TFindRec;
  Path: String;
begin
  Result := _UnlinkOwnedReferences(Root);
  if not Result or not DirExists(Root) then Exit;
  if FindFirst(AddBackslash(Root) + '*', Entry) then
  begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then
        begin
          Path := AddBackslash(Root) + Entry.Name;
          if not _Inside(Path, Root) then begin Result := False; Exit; end;
          if (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          begin
            if not _DeleteOwnedTree(Path) then begin Result := False; Exit; end;
          end
          else if not DeleteFile(Path) then begin Result := False; Exit; end;
        end;
      until not FindNext(Entry);
    finally FindClose(Entry); end;
  end;
  Result := RemoveDir(Root);
end;

function _CleanSkinFiles(const Root: String): Boolean;
var
  Entry: TFindRec;
  Path, Ext: String;
begin
  Result := _ValidateTree(Root);
  if not Result or not DirExists(Root) then Exit;
  if FindFirst(AddBackslash(Root) + '*', Entry) then
  begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then
        begin
          Path := AddBackslash(Root) + Entry.Name;
          if not _Inside(Path, Root) then begin Result := False; Exit; end;
          if (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          begin
            if CompareText(Entry.Name, '.chroma_art') = 0 then
            begin
              if not _DeleteOwnedTree(Path) then begin Result := False; Exit; end;
            end
            else begin
              if not _CleanSkinFiles(Path) then begin Result := False; Exit; end;
              RemoveDir(Path); { Only empty subdirectories; preserve unrelated files. }
            end;
          end
          else begin
            Ext := Lowercase(ExtractFileExt(Entry.Name));
            if (Ext = '.zip') or (Ext = '.fantome') or (Ext = '.part') or
               (CompareText(Entry.Name, '.skin_sync_state.json') = 0) or
               (CompareText(Entry.Name, '.skin_manifest.json') = 0) then
              if not DeleteFile(Path) then begin Result := False; Exit; end;
          end;
        end;
      until not FindNext(Entry);
    finally FindClose(Entry); end;
  end;
end;

function _CleanExternalSkinCache(const Root: String): Boolean;
begin
  Result := True;
  if Root = '' then Exit;
  if not _SafeDirectory(Root) then begin Result := False; Exit; end;
  if not DirExists(Root) then Exit;
  { The runtime only accepts custom libraries carrying its own marker. }
  if not FileExists(AddBackslash(Root) + '.aarose-skin-library') then
  begin Result := False; Exit; end;
  Result := _CleanSkinFiles(Root);
  if Result then
  begin
    { Keep ownership until the complete upgrade reset commits; retries need it. }
  end;
end;
