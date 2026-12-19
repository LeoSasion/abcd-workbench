import { lazy, type ComponentProps } from 'react';
import {
  BusinessDashboardChoiceDialog,
  DashboardDeleteDialog,
  DashboardDiscardDialog,
  DashboardFormDialog,
  ImportJobDeleteDialog,
  WidgetDeleteDialog,
  WidgetDuplicateDialog,
} from './DashboardDialogs';
import { ConnectorActionDialog, RelationshipDeleteDialog } from './MetadataDialogs';
import { SourceDeleteDialog, SourceRenameDialog, ViewDeleteDialog } from './ViewSourceDialogs';

const ViewFormDialog = lazy(() => import('./ViewFormDialog'));

export type AppDialogLayerProps = {
  dashboardDiscard: ComponentProps<typeof DashboardDiscardDialog>;
  businessDashboard: ComponentProps<typeof BusinessDashboardChoiceDialog>;
  widgetDelete: ComponentProps<typeof WidgetDeleteDialog>;
  widgetDuplicate: ComponentProps<typeof WidgetDuplicateDialog>;
  viewForm: ComponentProps<typeof ViewFormDialog>;
  viewDelete: ComponentProps<typeof ViewDeleteDialog>;
  sourceRename: ComponentProps<typeof SourceRenameDialog>;
  sourceDelete: ComponentProps<typeof SourceDeleteDialog>;
  dashboardForm: ComponentProps<typeof DashboardFormDialog>;
  dashboardDelete: ComponentProps<typeof DashboardDeleteDialog>;
  connectorAction: ComponentProps<typeof ConnectorActionDialog>;
  relationshipDelete: ComponentProps<typeof RelationshipDeleteDialog>;
  importJobDelete: ComponentProps<typeof ImportJobDeleteDialog>;
};

export function AppDialogLayer(props: AppDialogLayerProps) {
  return (
    <>
      <DashboardDiscardDialog {...props.dashboardDiscard} />
      <BusinessDashboardChoiceDialog {...props.businessDashboard} />
      <WidgetDeleteDialog {...props.widgetDelete} />
      <WidgetDuplicateDialog {...props.widgetDuplicate} />
      {props.viewForm.state && <ViewFormDialog {...props.viewForm} />}
      <ViewDeleteDialog {...props.viewDelete} />
      <SourceRenameDialog {...props.sourceRename} />
      <SourceDeleteDialog {...props.sourceDelete} />
      <DashboardFormDialog {...props.dashboardForm} />
      <DashboardDeleteDialog {...props.dashboardDelete} />
      <ConnectorActionDialog {...props.connectorAction} />
      <RelationshipDeleteDialog {...props.relationshipDelete} />
      <ImportJobDeleteDialog {...props.importJobDelete} />
    </>
  );
}
