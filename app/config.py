"""Settings and service status. Every value is optional so the app always starts without keys."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/ration_bolo.db"
    # No login wall (F24): the dealer and admin pages are open while these are unset,
    # which is the default and the live-link setting. Set them in production.
    dealer_pin: str = ""
    admin_pin: str = ""
    public_base_url: str = ""
    repo_url: str = "https://github.com/sandeep-sakilam/ration-bolo"
    seed_demo: bool = True
    # Shared-demo safety (F23): "auto" = on whenever demo data is seeded, "on", or "off".
    demo_mode: str = "auto"
    default_state_pack: str = "telangana"

    # Adapter selection: "auto" uses a real adapter when its keys are set, "mock" forces mocks.
    speech_mode: str = "auto"
    messaging_mode: str = "auto"
    speech_timeout_seconds: float = 6.0

    # Wispr Flow (primary speech-to-text).
    wispr_api_key: str = ""
    wispr_base_url: str = "https://platform-api.wisprflow.ai/api/v1/dash"

    # Sarvam AI (backup speech-to-text and reply voice).
    sarvam_api_key: str = ""
    llm_fallback: str = "off"  # on: language-model understanding fallback (F50)
    llm_model: str = "sarvam-105b-conversations"
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v3"
    sarvam_tts_speaker: str = "kavya"

    # Twilio (voice, WhatsApp sandbox, SMS).
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_voice_number: str = ""
    twilio_whatsapp_number: str = ""
    twilio_sms_number: str = ""

    # Telephony provider for outbound calls and SMS: "twilio" (default) or "exotel" (stub).
    telephony_provider: str = "twilio"
    exotel_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_caller_id: str = ""
    exotel_subdomain: str = "api.in.exotel.com"
    exotel_flow_url: str = ""
    exotel_dlt_entity_id: str = ""
    exotel_dlt_template_id: str = ""

    # Public PDS data (shop-wise sales from the state's public portal): "auto" reads a state
    # portal only when its pack enables it (else demo fixtures), "mock" fixtures only, "off".
    public_pds_mode: str = "auto"
    public_pds_fixtures: str = "tests/fixtures/public_pds"
    # Official complaint routing: "auto" (prepared complaint text by SMS/WhatsApp, plus a
    # helpline handoff on calls when a helpline number is configured), "prepared", "helpline"
    # or "mock" (record only). Contacts override the state pack's grievance section.
    grievance_channel: str = "auto"
    grievance_helpline_number: str = ""
    district_grievance_contact: str = ""
    # Salt for hashing reporters' phone numbers (cardholder reports store only the hash).
    reporter_salt: str = "ration-bolo-reporter-salt"
    # Optional second Twilio number for free missed-call check-ins (answered with <Reject>).
    twilio_checkin_number: str = ""

    audio_cache_dir: str = "./data/audio_cache"
    scheduler_enabled: bool = True
    # After a caller registers a card by digits, send a one-time code by SMS to verify the
    # phone ("optional": caller may skip; "off": never ask).
    link_verification: str = "optional"

    @property
    def demo_active(self) -> bool:
        return self.demo_mode == "on" or (self.demo_mode == "auto" and self.seed_demo)

    @property
    def wispr_ready(self) -> bool:
        return self.speech_mode != "mock" and bool(self.wispr_api_key)

    @property
    def sarvam_ready(self) -> bool:
        return self.speech_mode != "mock" and bool(self.sarvam_api_key)

    @property
    def exotel_ready(self) -> bool:
        return (
            self.messaging_mode != "mock"
            and self.telephony_provider == "exotel"
            and bool(self.exotel_sid and self.exotel_api_key and self.exotel_api_token)
        )

    @property
    def twilio_ready(self) -> bool:
        return (
            self.messaging_mode != "mock"
            and bool(self.twilio_account_sid)
            and bool(self.twilio_auth_token)
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
