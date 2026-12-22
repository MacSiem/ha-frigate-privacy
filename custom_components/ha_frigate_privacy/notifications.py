"""Optional privacy-safe notifications; camera control remains independent."""
from __future__ import annotations
import asyncio
import hashlib
import logging
from .const import EVENT_STATE_CHANGED
from .config_flow import notification_destinations
from .scope import all_returned, full_scope
_LOGGER = logging.getLogger(__name__)

class FrigatePrivacyNotifications:
    def __init__(self, hass, entry, storage):
        self.hass, self.entry, self.storage = hass, entry, storage
        self._unsubscribe = None
        self._tasks = set()
        self._last = {}
        self._lock = asyncio.Lock()

    def async_start(self):
        self._unsubscribe = self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._event)

    async def _event(self, event):
        if not self.entry.options.get('notify_destination'):
            return
        task = self.hass.async_create_task(self._notify(event.data.get('camera_id')))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _notify(self, camera_id):
        async with self._lock:
            if not camera_id:
                return
            record = await self.storage.async_get_record(camera_id)
            # Storage can wait. Apply the user's latest recipient/event choices
            # after that wait, immediately before reserving and sending.
            options = self.entry.options
            destination = options.get('notify_destination', '')
            if not record or not destination or destination not in notification_destinations(self.hass):
                return
            phase = record.get('phase')
            scheduled = record.get('source') == 'schedule'
            polish = str(getattr(getattr(self.hass, 'config', None), 'language', '') or '').lower().startswith('pl')
            # May go to a phone or an outside service: never names the camera.
            if phase in {'partial', 'error'} and options.get('notify_errors', True):
                message = (
                    'Prywatność kamery nie jest potwierdzona: kamera może nadal nagrywać lub pokazywać obraz. Sprawdź ją na karcie Frigate Privacy.'
                    if polish else
                    'Camera privacy is not confirmed: the camera may still record or show video. Check it in the Frigate Privacy card.')
            elif phase == 'paused' and options.get('notify_scheduled' if scheduled else 'notify_paused', False):
                message = (
                    'Wstrzymano część funkcji kamery. Kamera może nadal nagrywać.' if polish else
                    'Some camera functions are paused. The camera may still record.'
                ) if not full_scope(record) else (
                    ('Prywatność kamery włączona zgodnie z harmonogramem.' if scheduled else 'Prywatność kamery włączona.')
                    + ' Zatrzymane jest tylko to, co pokazuje karta Frigate Privacy. Aplikacja producenta kamery i już otwarte podglądy mogą nadal pokazywać obraz i dźwięk; Frigate nie może ich zatrzymać.'
                    if polish else
                    ('Camera privacy is on as scheduled.' if scheduled else 'Camera privacy is on.')
                    + " Only what the Frigate Privacy card lists is stopped. The camera's own app and streams that are already open may still show video and sound; Frigate cannot stop them.")
            elif phase == 'active' and options.get('notify_scheduled' if scheduled else 'notify_resumed', False) and record.get('reason') != 'manual_override':
                returned = all_returned(record)
                message = (
                    ('Prywatność kamery wyłączona zgodnie z harmonogramem.' if scheduled else 'Prywatność kamery wyłączona.')
                    + (' To, co wyłączyła, zostało włączone ponownie.' if returned
                       else ' Sprawdź kamerę na karcie Frigate Privacy.')
                    if polish else
                    ('Camera privacy is off as scheduled.' if scheduled else 'Camera privacy is off.')
                    + (' What it turned off was turned on again.' if returned
                       else ' Check the camera in the Frigate Privacy card.'))
            else:
                return
            signature = (destination, phase, record.get('generation'), record.get('operation_id'), record.get('resume_operation_id'))
            if self._last.get(camera_id) == signature:
                return
            # Reserve before delivery: repeated state events must not flood a phone.
            self._last[camera_id] = signature
            notification_id = 'ha_frigate_privacy_optional_' + hashlib.sha256(camera_id.encode()).hexdigest()[:16]
            await self._async_deliver(destination, message, notification_id)

    def snapshot(self):
        """Read saved preferences only; never imply confirmed delivery."""
        options = self.entry.options
        destination = options.get('notify_destination', '')
        destinations = notification_destinations(self.hass)
        return {
            'destination': destination,
            'label': destinations.get(destination, destination),
            'available': self._destination_available(destination, destinations),
            'events': {name: bool(options.get('notify_' + name, name == 'errors'))
                       for name in ('errors', 'paused', 'resumed', 'scheduled')},
        }

    def _destination_available(self, destination, destinations):
        if not destination or destination not in destinations:
            return False
        if destination.startswith('entity:'):
            return self.hass.services.has_service('notify', 'send_message')
        domain, service = destination.split('.', 1)
        return self.hass.services.has_service(domain, service)

    async def async_test(self):
        """Explicit generic test of the latest saved channel; no state or dedup writes."""
        destination = self.entry.options.get('notify_destination', '')
        if not self._destination_available(destination, notification_destinations(self.hass)):
            return {'status': 'no_channel'}
        status = await self._async_deliver(
            destination, 'Frigate Privacy — test', 'ha_frigate_privacy_notification_test'
        )
        return {'status': status}

    async def _async_deliver(self, destination, message, notification_id):
        data = {'title': 'Frigate Privacy', 'message': message}
        if destination == 'persistent_notification.create':
            data['notification_id'] = notification_id
            domain, service = 'persistent_notification', 'create'
        elif destination.startswith('entity:'):
            data['entity_id'] = destination.removeprefix('entity:')
            domain, service = 'notify', 'send_message'
        else:
            domain, service = destination.split('.', 1)
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except Exception as error:
            _LOGGER.warning('Optional privacy notification failed (%s)', type(error).__name__)
            return 'error'
        return 'ha_accepted'

    async def async_stop(self):
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._last.clear()
