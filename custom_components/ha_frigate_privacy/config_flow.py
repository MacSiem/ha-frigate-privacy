"""Config flow for Frigate Privacy."""

from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.core import callback

from .const import DOMAIN, OPTION_HARD_STOP_ADDON, OPTION_HARD_STOP_ENABLED, OPTION_HOUSEHOLD_CAN_PAUSE, OPTION_RESTREAM_LITERAL_CREDENTIALS


class FrigatePrivacyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Single-instance setup flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial setup step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(title="Frigate Privacy", data={})

        return self.async_show_form(step_id="user", data_schema=None)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return FrigatePrivacyOptionsFlow()


def notification_destinations(hass):
    """Only available HA notification actions or notify entities are selectable."""
    values = {'': 'Off', 'persistent_notification.create': 'Notifications in Home Assistant'}
    for service in hass.services.async_services().get('notify', {}):
        if service not in {'reload', 'send_message'}:
            values['notify.' + service] = 'notify.' + service
    if hass.services.has_service('notify', 'send_message'):
        for state in hass.states.async_all('notify'):
            if state.state != 'unavailable':
                values['entity:' + state.entity_id] = state.name
    return values


class FrigatePrivacyOptionsFlow(config_entries.OptionsFlow):
    """Optional notifications and explicitly trusted HA action sources."""
    async def async_step_init(self, user_input=None):
        import voluptuous as vol
        from homeassistant.helpers import selector
        destinations = notification_destinations(self.hass)
        from .hard_stop import supervisor_available, HardStopManager  # noqa: PLC0415
        # The hard stop is offered only on Supervisor installs with a Frigate add-on.
        addons = HardStopManager(self.hass, None, self.config_entry).addons() if supervisor_available(self.hass) else []
        addon_slugs = [item['slug'] for item in addons]
        errors = {}
        ui_values = {'': 'off', 'persistent_notification.create': 'home_assistant'}
        saved_values = {value: key for key, value in ui_values.items()}
        if user_input is not None:
            user_input = dict(user_input)
            user_input['notify_destination'] = saved_values.get(user_input.get('notify_destination', ''), user_input.get('notify_destination', ''))
            if (user_input.get('notify_destination', '') not in destinations
                    and user_input.get('notify_destination', '') != self.config_entry.options.get('notify_destination', '')):
                errors['notify_destination'] = 'invalid_destination'
            elif any(not isinstance(value, str) or not value.startswith(('automation.', 'script.'))
                     for value in user_input.get('trusted_actions', [])):
                errors['trusted_actions'] = 'invalid_action'
            elif (user_input.get(OPTION_HARD_STOP_ADDON) is not None
                  and user_input.get(OPTION_HARD_STOP_ADDON) not in addon_slugs):
                errors[OPTION_HARD_STOP_ADDON] = 'invalid_addon'
            else:
                return self.async_create_entry(title='', data=user_input)
        options = {**self.config_entry.options, **(user_input or {})}
        # Keep a saved, currently unavailable destination visible without making
        # it valid for a new selection or silently redirecting to Home Assistant.
        saved_destination = self.config_entry.options.get('notify_destination', '')
        if saved_destination and saved_destination not in destinations:
            unavailable = ('niedostępny' if self.hass.config.language.startswith('pl')
                           else 'unavailable')
            destinations[saved_destination] = f'{saved_destination} ({unavailable})'
        schema = {
            vol.Required('notify_destination', default=ui_values.get(options.get('notify_destination', ''), options.get('notify_destination', ''))): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[{'value':ui_values.get(value, value), 'label':label} for value,label in destinations.items()], translation_key='notification_destination', mode=selector.SelectSelectorMode.DROPDOWN)),
            vol.Required('notify_errors', default=options.get('notify_errors', True)): bool,
            vol.Required('notify_paused', default=options.get('notify_paused', False)): bool,
            vol.Required('notify_resumed', default=options.get('notify_resumed', False)): bool,
            vol.Required('notify_scheduled', default=options.get('notify_scheduled', False)): bool,
            vol.Optional('trusted_actions', default=options.get('trusted_actions', [])): selector.EntitySelector(selector.EntitySelectorConfig(domain=['automation','script'], multiple=True)),
            # Off by default: non-admin users may only pause and resume.
            vol.Required(OPTION_HOUSEHOLD_CAN_PAUSE, default=bool(options.get(OPTION_HOUSEHOLD_CAN_PAUSE, False))): bool,
            vol.Required(OPTION_RESTREAM_LITERAL_CREDENTIALS, default=options.get(OPTION_RESTREAM_LITERAL_CREDENTIALS) is True): bool,
        }
        if addons:
            # Opt-in, off by default: stopping the add-on stops Frigate and its
            # go2rtc restream for every camera.
            schema[vol.Required(OPTION_HARD_STOP_ENABLED, default=bool(options.get(OPTION_HARD_STOP_ENABLED, False)))] = bool
            if len(addons) > 1:
                saved_addon = options.get(OPTION_HARD_STOP_ADDON)
                schema[vol.Required(OPTION_HARD_STOP_ADDON, default=saved_addon if saved_addon in addon_slugs else addon_slugs[0])] = selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[{'value': item['slug'], 'label': f"{item['name']} ({item['slug']})"} for item in addons],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
        return self.async_show_form(step_id='init', errors=errors, data_schema=vol.Schema(schema))
