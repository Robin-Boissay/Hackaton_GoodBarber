"""Modèle d'entrée flexible : nom, description, lien ou ensemble de références."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


EntityType = Literal["entreprise", "collectivite", "association", "personnalite", "autre"]


class InputQuery(BaseModel):
    name: Optional[str] = Field(
        default=None,
        description="Nom de l'entreprise, collectivité, association ou personnalité publique.",
    )
    description: Optional[str] = Field(
        default=None,
        description="Description libre de l'activité, de la localisation ou des objectifs.",
    )
    urls: list[str] = Field(
        default_factory=list,
        description="Un ou plusieurs liens (site officiel, réseau social, article, fiche annuaire).",
    )
    references: list[str] = Field(
        default_factory=list,
        description="Références complémentaires textuelles (ex: SIRET, ville, handle social, mot-clé).",
    )
    entity_type_hint: Optional[EntityType] = Field(
        default=None,
        description="Indice facultatif sur la catégorie d'entité.",
    )
    logo_url: Optional[str] = Field(
        default=None,
        description="URL de logo fournie manuellement par le client (optionnel).",
    )
    language: str = Field(default="fr", description="Langue cible de l'application.")
    authorized_site: bool = Field(
        default=False,
        description="Le client autorise l'outil à consulter son site comme un navigateur ordinaire "
        "(utile quand le site refuse les robots : feuilles de style, logo et polices en 403).",
    )
    no_official_website: bool = Field(
        default=False,
        description="L'entité n'a pas de site web officiel (réseaux sociaux uniquement) : empêche d'associer un site web homonyme.",
    )

    @model_validator(mode="after")
    def validate_at_least_one_input(self) -> "InputQuery":
        has_name = bool(self.name and self.name.strip())
        has_desc = bool(self.description and self.description.strip())
        has_urls = any(u.strip() for u in self.urls)
        has_refs = any(r.strip() for r in self.references)
        if not (has_name or has_desc or has_urls or has_refs):
            raise ValueError(
                "Au moins un champ d'entrée (name, description, urls ou references) doit être renseigné."
            )
        return self

    def display_label(self) -> str:
        if self.name and self.name.strip():
            return self.name.strip()
        if self.urls:
            return self.urls[0].strip()
        if self.description:
            return self.description.strip()[:60]
        return self.references[0].strip()[:60]
