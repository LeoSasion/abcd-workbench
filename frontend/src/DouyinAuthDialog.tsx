import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';

import { AppDialogFrame } from './AppDialogFrame';
import type { DouyinAuthStatus, DouyinBridgeStatus } from './types';

export function DouyinAuthDialog({
  open,
  auth,
  bridge,
  busy,
  phone,
  smsCode,
  onClose,
  onStart,
  onToggleBrowser,
  onPhoneChange,
  onSmsCodeChange,
  onSubmitPhone,
  onSubmitSms,
  onStartRiskSms,
  onResendRiskSms,
  onClear,
}: {
  open: boolean;
  auth: DouyinAuthStatus | null;
  bridge: DouyinBridgeStatus | null;
  busy: boolean;
  phone: string;
  smsCode: string;
  onClose: () => void;
  onStart: () => void;
  onToggleBrowser: () => void;
  onPhoneChange: (value: string) => void;
  onSmsCodeChange: (value: string) => void;
  onSubmitPhone: () => void;
  onSubmitSms: () => void;
  onStartRiskSms: () => void;
  onResendRiskSms: () => void;
  onClear: () => void;
}) {
  if (!open) return null;
  const bridgeMessage = bridge?.message || '';
  const riskState = Boolean(bridge?.loginState?.needsIdentityVerification)
    || /二次身份验证|身份验证|安全验证|接收短信验证码|接收手机验证码|短信验证码/i.test(bridgeMessage);
  const qrDataUrl = riskState ? '' : bridge?.qrDataUrl || '';
  const statusText = riskState
    ? '需要二次身份验证'
    : bridge?.authenticated
      ? '已扫码登录，后台已保存桥接状态'
      : bridge?.running
        ? qrDataUrl
          ? '已提取二维码，等待扫码确认'
          : '等待电脑端页面生成二维码'
        : '尚未启动二维码桥接';
  const qrSourceLabel = bridge?.qrSource
    ? bridge.qrSource === 'img-src'
      ? '图片资源'
      : bridge.qrSource === 'canvas-data'
        ? 'Canvas 二维码'
        : bridge.qrSource === 'background-image'
          ? '背景图片资源'
          : bridge.qrSource === 'svg-inline'
            ? 'SVG 二维码'
            : bridge.qrSource
    : '';

  return (
    <AppDialogFrame
      ariaLabel="抖音登录桥接"
      eyebrow="达人昵称同步"
      title="抖音登录桥接"
      busy={busy}
      modalClassName="douyin-auth-modal"
      onClose={onClose}
      actions={(
        <>
          <Button onClick={onClear} loading={busy} disabled={!auth?.enabled}>清除桥接</Button>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button theme="solid" loading={busy} onClick={bridge?.running ? onToggleBrowser : onStart}>
            显示/隐藏浏览器
          </Button>
        </>
      )}
    >
          <div className="app-modal-meta">
            <span>当前状态</span>
            <strong>{statusText}</strong>
            <em>
              {riskState
                ? (bridge?.message || '抖音要求二次身份验证，请在下方完成短信验证码验证。')
                : auth?.enabled
                  ? `本地桥接更新时间：${auth.updatedAt || '未知'} · Cookie 长度 ${auth.cookieLength}`
                  : (bridge?.message || '点击“显示/隐藏浏览器”，系统会在本机 Chrome 打开抖音官方网页登录页。')}
            </em>
          </div>
          <div className="douyin-qr-stage">
            {qrDataUrl ? (
              <>
                <img src={qrDataUrl} alt="抖音登录二维码" />
                <span className="douyin-qr-source">
                  {qrSourceLabel ? `来源：${qrSourceLabel}` : '来源：页面二维码资源'}
                  {bridge?.qrElement ? ` · ${bridge.qrElement}` : ''}
                </span>
              </>
            ) : (
              <div className={`douyin-qr-placeholder${riskState ? ' risk-state' : ''}`}>
                {riskState && <span className="douyin-risk-avatar" aria-hidden="true">验</span>}
                <strong>{riskState ? '需要二次身份验证' : bridge?.authenticated ? '已登录' : '等待生成二维码'}</strong>
                <span>{riskState ? '扫码已通过，抖音要求短信验证码确认；系统会优先自动点击接收验证码。' : bridge?.authenticated ? '现在可以关闭弹窗并点击“从抖音同步”。' : (bridge?.message || '点击下方按钮显示电脑端登录页，二维码会随心跳自动刷新。')}</span>
              </div>
            )}
          </div>
          {riskState && (
            <div className="douyin-risk-card">
              <div className="douyin-bridge-form-head">
                <strong>二次身份验证</strong>
                <span>系统已识别到抖音风控页，不再把头像当二维码显示；若页面还停在选择项，会自动点击接收短信验证码。</span>
              </div>
              <span className="douyin-risk-note">{bridgeMessage || '请查看手机短信，并在备用验证里输入验证码。'}</span>
              {bridge?.loginState?.canVerifyPassword && <span className="douyin-risk-note">页面也提供密码验证；当前系统只桥接短信验证码，密码验证请在官方浏览器窗口中完成。</span>}
            </div>
          )}
          <div className="douyin-bridge-form">
            <div className="douyin-bridge-form-head">
              <strong>备用验证</strong>
              <span>{riskState ? '当前只需要短信验证码，不需要再输入手机号。' : '可能只需扫码、只需短信，或扫码后还要短信/安全确认。'}</span>
            </div>
            <div className={riskState ? 'douyin-bridge-form-grid risk-only' : 'douyin-bridge-form-grid'}>
              {!riskState && (
                <>
                  <label>
                    <span>手机号</span>
                    <Input
                      value={phone}
                      onChange={onPhoneChange}
                      placeholder="仅转发到官方页面"
                      disabled={busy}
                    />
                  </label>
                  <Button onClick={onSubmitPhone} loading={busy} disabled={!phone.trim()}>发送到抖音页</Button>
                </>
              )}
              <label>
                <span>验证码</span>
                <Input
                  value={smsCode}
                  onChange={onSmsCodeChange}
                  placeholder="收到后填写"
                  disabled={busy}
                />
              </label>
              <Button onClick={onSubmitSms} loading={busy} disabled={!smsCode.trim()}>提交验证码</Button>
              {riskState && <Button onClick={onStartRiskSms} loading={busy} disabled={!bridge?.running}>接收验证码</Button>}
              {riskState && <Button onClick={onResendRiskSms} loading={busy} disabled={!bridge?.running}>重新发送</Button>}
            </div>
          </div>
          <div className="sheet-banner compact-warning">二维码只从抖音电脑端页面的 DOM 图片、Canvas、SVG 或背景图资源中提取，并会过滤新手指引图；不使用整页截图。手机号和验证码只转发到本机官方抖音页面，不写入数据库；系统只保存登录成功后的本地 Cookie。</div>
    </AppDialogFrame>
  );
}
