
import xml.etree.ElementTree as ET

from provisioning.windows.identity import (
    generate_windows_identity,
    generate_secure_password
)


UNATTEND_NS = "urn:schemas-microsoft-com:unattend"

WCM_NS = "http://schemas.microsoft.com/WMIConfig/2002/State"

ET.register_namespace("", UNATTEND_NS)
ET.register_namespace("wcm", WCM_NS)


def add_element(parent, name, value=None, attributes=None):

    element = ET.SubElement(
        parent,
        f"{{{UNATTEND_NS}}}{name}",
        attributes or {}
    )

    if value is not None:
        element.text = str(value)

    return element


def create_component(root, configuration_pass):

    settings = add_element(
        root,
        "settings",
        attributes={"pass": configuration_pass}
    )

    return add_element(
        settings,
        "component",
        attributes={
            "name": "Microsoft-Windows-Shell-Setup",
            "processorArchitecture": "amd64",
            "publicKeyToken": "31bf3856ad364e35",
            "language": "neutral",
            "versionScope": "nonSxS"
        }
    )


def validate_custom_password(password, username):
    if not isinstance(password, str) or not 12 <= len(password) <= 64 or not password.isascii() or not password.isprintable() or not all((
        any(c.isupper() for c in password), any(c.islower() for c in password),
        any(c.isdigit() for c in password), any(not c.isalnum() and not c.isspace() for c in password)
    )) or username.lower() in password.lower():
        raise ValueError("Use a Windows password of 12–64 printable ASCII characters with uppercase, lowercase, number and symbol; omit the username.")


def generate_unattend_xml(
    vm_id,
    os_id,
    computer_name,
    username,
    *,
    password=None
):

    identity = generate_windows_identity(
        vm_id,
        os_id,
        computer_name,
        username
    )

    if password is None:
        password = generate_secure_password()
    else:
        validate_custom_password(password,identity["username"])

    root = ET.Element(
        f"{{{UNATTEND_NS}}}unattend"
    )

    specialize = create_component(
        root,
        "specialize"
    )

    add_element(
        specialize,
        "ComputerName",
        identity["computer_name"]
    )

    oobe = create_component(
        root,
        "oobeSystem"
    )

    oobe_settings = add_element(oobe, "OOBE")

    add_element(oobe_settings, "HideEULAPage", "true")
    add_element(oobe_settings, "HideOnlineAccountScreens", "true")
    add_element(oobe_settings, "HideWirelessSetupInOOBE", "true")
    add_element(oobe_settings, "ProtectYourPC", "3")

    settings = root.find(
        f"{{{UNATTEND_NS}}}settings[@pass='oobeSystem']"
    )

    international = add_element(
        settings,
        "component",
        attributes={
            "name": "Microsoft-Windows-International-Core",
            "processorArchitecture": "amd64",
            "publicKeyToken": "31bf3856ad364e35",
            "language": "neutral",
            "versionScope": "nonSxS"
        }
    )

    add_element(international, "InputLocale", "en-US")
    add_element(international, "SystemLocale", "en-US")
    add_element(international, "UILanguage", "en-US")
    add_element(international, "UserLocale", "en-US")

    user_accounts = add_element(
        oobe,
        "UserAccounts"
    )

    local_accounts = add_element(
        user_accounts,
        "LocalAccounts"
    )

    local_account = add_element(
        local_accounts,
        "LocalAccount",
        attributes={
            f"{{{WCM_NS}}}action": "add"
        }
    )

    password_element = add_element(
        local_account,
        "Password"
    )

    add_element(
        password_element,
        "Value",
        password
    )

    add_element(
        password_element,
        "PlainText",
        "true"
    )

    add_element(
        local_account,
        "Description",
        "chmod777 tenant account"
    )

    add_element(
        local_account,
        "DisplayName",
        identity["username"]
    )

    add_element(
        local_account,
        "Group",
        "Users"
    )

    add_element(
        local_account,
        "Name",
        identity["username"]
    )

    ET.indent(root, space="    ")

    xml_content = ET.tostring(
        root,
        encoding="utf-8",
        xml_declaration=True
    ).decode("utf-8")

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "computer_name": identity["computer_name"],
        "username": identity["username"],
        "password": password,
        "xml_content": xml_content,
        "provisioning_method": "windows_sysprep",
        "contains_sensitive_data": True,
        "approved_for_deployment": False
    }
