import type { Dispatch, SetStateAction } from 'react';
import type { UserWorkspaceInfo, WorkspaceInfo } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

export type WorkspaceScopeGuard = {
  requestScope?: WorkspaceRequestScope;
  scopeIsCurrent: (scope: WorkspaceRequestScope) => boolean;
};

export type WorkspaceNavigationRegistry = {
  userWorkspaces: UserWorkspaceInfo[];
  workspaces: WorkspaceInfo[];
  setUserWorkspaces: Dispatch<SetStateAction<UserWorkspaceInfo[]>>;
  setWorkspaces: Dispatch<SetStateAction<WorkspaceInfo[]>>;
  requestDiscardDashboardChanges: (label: string, run: () => void) => void;
};
