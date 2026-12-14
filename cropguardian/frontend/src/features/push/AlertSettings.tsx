import { useTranslation } from 'react-i18next'
import { Card } from '../../components/ui/card'
import { SwitchField } from '../../components/ui/controls'
import {
  PushDeniedError,
  pushSupported,
  useAlertConsent,
  usePushSubscribed,
  useSetAlertConsent,
  useTogglePush,
  useVapidKey,
} from './push'

/** Farmer's alert choices (D-055/D-057): (1) the push_alerts consent, which also gates in-app
 * notifications, and (2) phone notifications, shown only when the browser and server support it. */
export function AlertSettings() {
  const { t } = useTranslation()
  const consent = useAlertConsent()
  const setConsent = useSetAlertConsent()
  const vapid = useVapidKey()
  const subscribed = usePushSubscribed()
  const toggle = useTogglePush()
  const consentOn = consent.data === true
  const canPush = pushSupported() && vapid.data?.enabled === true
  const pushError = toggle.error
  return (
    <Card className="mt-4">
      <SwitchField
        label={t('cg.alerts.settings.consent')}
        description={t('cg.alerts.settings.consentHint')}
        checked={consentOn}
        disabled={consent.isPending || setConsent.isPending}
        onCheckedChange={(on) => setConsent.mutate(on)}
      />
      {consentOn && canPush ? (
        <SwitchField
          className="mt-2"
          label={t('cg.alerts.settings.phone')}
          description={t('cg.alerts.settings.phoneHint')}
          checked={subscribed.data === true}
          disabled={toggle.isPending || subscribed.isPending}
          onCheckedChange={(on) => toggle.mutate({ on, publicKey: vapid.data?.public_key ?? null })}
        />
      ) : null}
      {consentOn && !canPush && vapid.isSuccess ? (
        <p className="mt-2 text-sm text-muted">{t('cg.alerts.settings.inAppOnly')}</p>
      ) : null}
      {pushError ? (
        <p className="mt-2 text-sm text-danger" role="alert">
          {pushError instanceof PushDeniedError
            ? t('cg.alerts.settings.denied')
            : t('cg.alerts.settings.failed')}
        </p>
      ) : null}
      {setConsent.isError ? (
        <p className="mt-2 text-sm text-danger" role="alert">
          {t('cg.alerts.settings.failed')}
        </p>
      ) : null}
    </Card>
  )
}
