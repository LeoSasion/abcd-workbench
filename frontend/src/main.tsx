import React from 'react';
import ReactDOM from 'react-dom/client';
import ConfigContext from '@douyinfe/semi-ui/lib/es/configProvider/context';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
// Semi components already import their individual styles. Load the shared theme once.
import '@douyinfe/semi-ui/lib/es/_base/base.css';
import 'react-grid-layout/css/styles.css';
import './styles.css';
import './styles-foundation-responsive.css';
import './styles-controls.css';
import './styles-shell.css';
import './styles-shell-layout.css';
import './styles-settings.css';
import './styles-llm-settings.css';
import './styles-dark.css';
import './styles-relationships.css';
import './styles-workspaces.css';
import './styles-product.css';
import './styles-dashboard-editor.css';
import './styles-analysis.css';
import './styles-responsive.css';
import './styles-governance.css';
import './styles-views.css';
import './styles-pivot.css';
import './styles-data-workspaces.css';
import App from './App';
import { installToastAccessibility } from './toastAccessibility';
import { installViewportFloor } from './viewportFloor';
import './theme-final.css';

installToastAccessibility();
const appRoot = document.getElementById('root') as HTMLElement;
const viewport = installViewportFloor(appRoot);
const GLOBAL_FEEDBACK_Z_INDEX = 1600;
Toast.config({ getPopupContainer: () => viewport.liveRoot, zIndex: GLOBAL_FEEDBACK_Z_INDEX });

ReactDOM.createRoot(appRoot).render(
  <React.StrictMode>
    <ConfigContext.Provider value={{ getPopupContainer: () => viewport.overlayRoot }}>
      <App />
    </ConfigContext.Provider>
  </React.StrictMode>,
);
