"""Use operation-scoped Vault inputs or the native role's file input."""
from ansible.errors import AnsibleError
from ansible.plugins.loader import lookup_loader
from ansible.plugins.lookup import LookupBase


class LookupModule(LookupBase):
    def run(self, terms, variables=None, **kwargs):
        if len(terms) != 3:
            raise AnsibleError('RUNTIME_CREDENTIAL_INPUT_INVALID')
        reference, files, values = terms
        if values == {}:
            try:
                path = files[reference]
            except (TypeError, KeyError):
                raise AnsibleError('RUNTIME_CREDENTIAL_INPUT_MISSING') from None
            plugin = lookup_loader.get('ansible.builtin.file', loader=self._loader, templar=self._templar)
            return plugin.run([path], variables=variables, **kwargs)
        try:
            value = values[reference]
        except (TypeError, KeyError):
            raise AnsibleError('VAULT_APPLY_SECRET_MISSING') from None
        if not isinstance(value, str) or not value:
            raise AnsibleError('VAULT_APPLY_SECRET_MISSING')
        return [value if kwargs.get('rstrip') is False else value.rstrip()]
