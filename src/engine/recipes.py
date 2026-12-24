"""Tureen's own calls on recipes, as the engine makes them in process: listing and reading the recipes kept, checking a
document that is not kept, putting one (new, or replacing one by its id, which renames it), deleting one, and
importing one: checked, then put unless the checks found something or it is only tried (`dryRun`).

A document is checked as it is loaded (`agent.recipe.check`) against the tools the engine's context has and the
settings store, for the profile a run of the recipe would have from the caller (`names.run_profile`): from the window
an agent's, from a command the command's. Its tools are any a recipe's run may name, those for files and commands
making it a recipe that works in a folder (`agent.recipe.works_in_folder`); no document names a folder. A refusal
names the field. Reading and checking are the Read class, so a command the agent started may make them; putting,
deleting and importing write. Each change is told to every listener of `listen_changes` as
`notifications/recipes/list_changed` with the recipe's id."""
from gettext import gettext as _
from typing import Any, Optional

from ..agent import recipe as recipes
from ..recipe_store import NameTaken
from ..tools.registry import ToolRegistry
from . import names, own
from . import records as rec
from .errors import RecipeNotFoundError, RecipeRefusedError

# The profile a caller in process is taken to have: the window's tab's, whose recipe runs are an agent's.
IN_PROCESS = 'tab'


def row(found: dict) -> dict:
    """A recipe as a list shows it: its name, its words, its form and how many variables it has."""
    document = found['document']
    return {'id': found['id'], 'name': found['name'], 'description': document.get('description') or '',
            'kind': recipes.form(document), 'variables': len(document.get('variables') or ()),
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at'])}


def whole(found: dict) -> dict:
    """A recipe with its document."""
    return {'id': found['id'], 'name': found['name'], 'document': found['document'], 'format': found['format'],
            'createdAt': rec.timestamp(found['created_at']), 'updatedAt': rec.timestamp(found['updated_at'])}


def _taken(name: str) -> dict:
    return recipes.finding('name', _('{field}: another recipe is named {name}.').format(field='name', name=name))


class RecipeCalls(own.Part):
    """The engine's calls on recipes (`Engine` is made of this)."""

    def _recipe_profile(self, caller) -> str:
        return names.run_profile(caller.profile if caller is not None else IN_PROCESS, 'recipe')

    def _recipe_checked(self, document: dict, caller) -> tuple:
        """(the findings, and what the recipe would change when there are none, else None)."""
        registry = self.context.tools if self.context is not None else None
        profile = self._recipe_profile(caller)
        found = recipes.check(document, registry if registry is not None else ToolRegistry(), self.settings_store,
                              profile)
        return found, None if found else recipes.tightening(document, self.settings_store, profile)

    def _recipe_told(self, recipe_id: str) -> None:
        self._changed(own.RECIPES_CHANGED, {'recipeIds': [recipe_id]})

    def _recipe_put(self, document: dict, recipe_id: Optional[str]) -> tuple:
        """Store a checked document; (its row, whether it is new), told."""
        try:
            found, created = self.write(lambda: self.recipe_store.put(document, recipe_id))
        except KeyError:
            raise RecipeNotFoundError(_('There is no such recipe.'), {'id': recipe_id}) from None
        self._recipe_told(found['id'])
        return row(found), created

    def list_recipes(self, params: Any = None) -> dict:
        """`recipes/list`: every recipe kept, by name: `{id, name, description, kind, variables, createdAt,
        updatedAt}`, `kind` its form (`steps` or `prompt`) and `variables` how many it has."""
        own.params('recipes/list', self._in(params or {}))
        return self._out({'recipes': [row(found) for found in self.recipe_store.recipes()]})

    def get_recipe(self, params: Any) -> Optional[dict]:
        """`recipes/get`: the recipe of `id`, or of `name`, with its document; null where there is none."""
        params = own.params('recipes/get', self._in(params))
        found = (self.recipe_store.get(params['id']) if 'id' in params
                 else self.recipe_store.named(params['name']))
        return self._out(None if found is None else whole(found))

    def check_recipe(self, params: Any, caller=None) -> dict:
        """`recipes/check`: what the checks find in a document that is not kept, and, when they find nothing, what it
        would change for a run (`tightens`: for a recipe that works in a folder, `worksInFolder` too, which every place
        that shows what a file would do says in `agent.recipe.folder_words`, and its `check` where it has one, said in
        `agent.recipe.check_words`); nothing is stored and nothing is run."""
        params = own.params('recipes/check', self._in(params))
        found, tightens = self._recipe_checked(params['document'], caller)
        return self._out({'findings': found, 'tightens': tightens})

    def put_recipe(self, params: Any, caller=None) -> dict:
        """`recipes/put`: keep a document, new, or with `id` in place of that recipe (renamed when its name is
        another); `{recipe, created}`. RecipeRefusedError when its checks find something or another recipe has its
        name; RecipeNotFoundError for an id no recipe has."""
        params = own.params('recipes/put', self._in(params))
        document = params['document']
        found, _tightens = self._recipe_checked(document, caller)
        if found:
            raise RecipeRefusedError(found[0]['message'], {'findings': found})
        try:
            made, created = self._recipe_put(document, params.get('id'))
        except NameTaken as exc:
            taken = _taken(exc.name)
            raise RecipeRefusedError(taken['message'], {'findings': [taken]}) from None
        return self._out({'recipe': made, 'created': created})

    def delete_recipe(self, params: Any) -> dict:
        """`recipes/delete`: forget a recipe; whether there was one."""
        params = own.params('recipes/delete', self._in(params))
        deleted = bool(self.write(lambda: self.recipe_store.delete(params['id'])))
        if deleted:
            self._recipe_told(params['id'])
        return self._out({'deleted': deleted})

    def import_recipe(self, params: Any, caller=None) -> dict:
        """`recipes/import`: a document from elsewhere, checked and kept as a new recipe when the checks find
        nothing; `{findings, tightens}`, and `recipe` and `created` when it was kept. A name another recipe has is a
        finding (case set aside, naming the recipe as it is named). With `dryRun`, it is only checked: nothing is
        stored. Where nothing was found wrong, `skillsNotOn` has the skills it names that are not on here
        (`Engine._skills_not_on`), which its runs go without."""
        params = own.params('recipes/import', self._in(params))
        document = params['document']
        found, tightens = self._recipe_checked(document, caller)
        holder = None if found else self.recipe_store.named(document['name'])
        if holder is not None:
            found, tightens = [_taken(holder['name'])], None
        made: dict = {'findings': found, 'tightens': tightens}
        if not found and not params.get('dryRun'):
            try:
                made['recipe'], made['created'] = self._recipe_put(document, None)
            except NameTaken as exc:  # stored by another between the look and the write
                made.update(findings=[_taken(exc.name)], tightens=None)
        if not made['findings']:
            made.update(self._skills_not_on(document.get('skills') or ()))
        return self._out(made)
