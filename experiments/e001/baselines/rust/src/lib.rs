use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Item {
    pub id: String,
    pub name: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorCode {
    Unauthorized,
    NotFound,
    InvalidInput,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ServiceError {
    pub code: ErrorCode,
}

pub trait Repository: Send + Sync {
    fn get(&self, id: &str) -> Option<Item>;
    fn create(&self, name: &str) -> Item;

    // Default keeps existing repository implementations source-compatible.
    fn is_archived(&self, _id: &str) -> bool {
        false
    }
}

pub trait Authorizer: Send + Sync {
    fn require(&self, capability: &str) -> bool;
}

pub struct Service {
    repository: Arc<dyn Repository>,
    authorizer: Arc<dyn Authorizer>,
}

impl Service {
    pub fn new(repository: Arc<dyn Repository>, authorizer: Arc<dyn Authorizer>) -> Self {
        Self { repository, authorizer }
    }

    pub fn get_item(&self, id: &str) -> Result<Item, ServiceError> {
        self.get_item_with_options(id, None)
    }

    pub fn get_item_with_options(
        &self,
        id: &str,
        include_archived: Option<bool>,
    ) -> Result<Item, ServiceError> {
        if !self.authorizer.require("items.read") {
            return Err(ServiceError { code: ErrorCode::Unauthorized });
        }
        let item = self.repository
            .get(id)
            .ok_or(ServiceError { code: ErrorCode::NotFound })?;
        if self.repository.is_archived(id) && !include_archived.unwrap_or(false) {
            return Err(ServiceError { code: ErrorCode::NotFound });
        }
        Ok(item)
    }

    pub fn create_item(&self, name: &str) -> Result<Item, ServiceError> {
        if !self.authorizer.require("items.create") {
            return Err(ServiceError { code: ErrorCode::Unauthorized });
        }
        if name.trim().is_empty() {
            return Err(ServiceError { code: ErrorCode::InvalidInput });
        }
        Ok(self.repository.create(name))
    }
}

#[derive(Default)]
pub struct MemoryRepository {
    state: Mutex<(HashMap<String, Item>, HashSet<String>, u64)>,
}

impl MemoryRepository {
    pub fn archive(&self, id: &str) {
        let mut state = self.state.lock().expect("repository lock poisoned");
        if state.0.contains_key(id) {
            state.1.insert(id.to_owned());
        }
    }
}

impl Repository for MemoryRepository {
    fn get(&self, id: &str) -> Option<Item> {
        self.state.lock().expect("repository lock poisoned").0.get(id).cloned()
    }

    fn create(&self, name: &str) -> Item {
        let mut state = self.state.lock().expect("repository lock poisoned");
        state.2 += 1;
        let item = Item {
            id: format!("00000000-0000-0000-0000-{:012}", state.2),
            name: name.to_owned(),
        };
        state.0.insert(item.id.clone(), item.clone());
        item
    }

    fn is_archived(&self, id: &str) -> bool {
        self.state.lock().expect("repository lock poisoned").1.contains(id)
    }
}

pub struct StaticAuthorizer {
    capabilities: HashSet<String>,
}

impl StaticAuthorizer {
    pub fn new(capabilities: impl IntoIterator<Item = impl Into<String>>) -> Self {
        Self { capabilities: capabilities.into_iter().map(Into::into).collect() }
    }
}

impl Authorizer for StaticAuthorizer {
    fn require(&self, capability: &str) -> bool {
        self.capabilities.contains(capability)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn service(capabilities: &[&str]) -> Service {
        Service::new(
            Arc::new(MemoryRepository::default()),
            Arc::new(StaticAuthorizer::new(capabilities.iter().copied())),
        )
    }

    #[test]
    fn create_and_get_item() {
        let service = service(&["items.read", "items.create"]);
        let created = service.create_item("Desk lamp").unwrap();
        assert_eq!(service.get_item(&created.id).unwrap(), created);
    }

    #[test]
    fn optional_include_archived_preserves_legacy_get() {
        let repository = Arc::new(MemoryRepository::default());
        let service = Service::new(
            repository.clone(),
            Arc::new(StaticAuthorizer::new(["items.read", "items.create"])),
        );
        let created = service.create_item("Desk lamp").unwrap();
        repository.archive(&created.id);

        assert_eq!(service.get_item(&created.id).unwrap_err().code, ErrorCode::NotFound);
        assert_eq!(
            service.get_item_with_options(&created.id, Some(true)).unwrap(),
            created
        );
        assert_eq!(
            service.get_item_with_options(&created.id, Some(false)).unwrap_err().code,
            ErrorCode::NotFound
        );
    }

    #[test]
    fn missing_item_has_stable_error() {
        let error = service(&["items.read"]).get_item("missing").unwrap_err();
        assert_eq!(error.code, ErrorCode::NotFound);
    }

    #[test]
    fn blank_name_is_rejected() {
        let error = service(&["items.create"]).create_item("  ").unwrap_err();
        assert_eq!(error.code, ErrorCode::InvalidInput);
    }

    #[test]
    fn authorization_is_required_before_repository_access() {
        let error = service(&[]).create_item("Desk lamp").unwrap_err();
        assert_eq!(error.code, ErrorCode::Unauthorized);
    }
}
